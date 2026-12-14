"""Step 3: train, tune and validate the models.

What this script does
  * Scores every model with 5-fold SPATIAL cross-validation (whole 2 km blocks held out, the folds saved
    by 02_sample.py), refits it on all development rows, and scores it once on the locked test blocks.
  * Compares three tuning strategies for XGBoost at the same budget (50 evaluations each, every evaluation
    scored by the same 5 spatial folds, early stopping on the validation fold, no pruner so the comparison is fair):
    grid search, random search and Optuna TPE. The best configuration overall becomes "XGBoost (tuned)",
    refit with n_estimators fixed to the mean best iteration.
  * Tunes the RBF SVM (C x gamma) on a 10,000-row subsample, then scores the best one on 20,000 rows. The
    with/without-scaling experiment is kept (SVM and XGBoost on scaled vs raw features).
  * Compares validation schemes for the tuned XGBoost (in-sample, random holdout, random k-fold, stratified
    k-fold, spatial block k-fold, leave-one-block-out, locked test blocks): the gap is the spatial leakage.
  * Stores the L1 vs L2 logistic-regression coefficients, ROC/PR curves of the final model, McNemar's test
    between the tuned XGBoost and the runner-up, and picks the final map model.

Output: data/work/train_results.json (+ final_model.joblib, final_test_proba.npz, test_predictions.npz).

Restartable: every finished evaluation and model is cached (data/work/tuning_*.jsonl, svm_tuning.json,
train_cache/, optuna_xgb.db). Run again to resume, or with --force to start from scratch. Tuning is the long
part (budget 1.5-3 hours).

    python 03_train.py
    python 03_train.py --evals 50
    python 03_train.py --only-simple      # skip tuning, voting and stacking (quick smoke run)
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import time
import warnings

import joblib
import numpy as np
import optuna
from scipy.stats import binomtest
from sklearn.metrics import (accuracy_score, average_precision_score, cohen_kappa_score, confusion_matrix, f1_score,
                             log_loss, precision_recall_curve, precision_recall_fscore_support, roc_auc_score, roc_curve)
from sklearn.model_selection import KFold, StratifiedKFold, train_test_split

import common as C
import models as M

C.limit_threads()
log = C.log
warnings.filterwarnings("ignore")                       # saga convergence notices etc.
optuna.logging.set_verbosity(optuna.logging.WARNING)

SAMPLE = C.WORK_DIR / "sample_2021.npz"
CACHE = C.WORK_DIR / "train_cache"
MODEL_DIR = C.WORK_DIR / "models"
RESULTS = C.WORK_DIR / "train_results.json"
TUNED = "XGBoost (tuned)"
SVM_TUNED = "RBF SVM (tuned)"
VOTING, STACKING = "Voting ensemble", "Stacking ensemble"
# Models that can predict the whole map. Stacking could in principle, but its SVM member needs minutes per
# million pixels, so it is scored and compared but not used for the 33 million prediction pixels.
MAPABLE = [TUNED, "Random Forest (gini)", "Random Forest (entropy)", "ExtraTrees", "MLP", VOTING]
BIG_MODELS = {"Random Forest (gini)", "Random Forest (entropy)", "ExtraTrees", VOTING, STACKING}   # not saved unless final
CODES = C.CLASS_CODES


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# ------------------------------------------------------------------ data and splits
def load_data():
    d = np.load(SAMPLE)
    dev, test = ~d["is_test"], d["is_test"]
    return dict(
        Xd=d["X"][dev], yd=d["y"][dev].astype("int64") - 1, fold_d=d["fold"][dev], block_d=d["block"][dev],
        Xt=d["X"][test], yt=d["y"][test].astype("int64") - 1,
        dev_index=np.flatnonzero(dev), test_index=np.flatnonzero(test),
    )


def spatial_splits(fold_d):
    """List of (train_idx, val_idx) over the development rows, one per saved fold."""
    return [(np.flatnonzero(fold_d != k), np.flatnonzero(fold_d == k)) for k in range(1, 6)]


def check_splits(yd, splits):
    for i, (tr, va) in enumerate(splits, start=1):
        if len(np.unique(yd[tr])) < 5:
            raise SystemExit(f"Fold {i}: a class is missing from the training rows; re-run 02_sample.py "
                             "(the sample has too few blocks for that class).")


# ------------------------------------------------------------------ scoring
def score_all(y, pred, proba=None):
    out = dict(macro_f1=float(f1_score(y, pred, average="macro")),
               overall_accuracy=float(accuracy_score(y, pred)),
               kappa=float(cohen_kappa_score(y, pred)), log_loss=None)
    if proba is not None:
        out["log_loss"] = float(log_loss(y, np.clip(proba, 1e-7, 1), labels=range(5)))
    return out


def inner_splits(fold_d, tr):
    """Spatial folds inside the outer training rows `tr` (used as the stacking model's own cv)."""
    fd = fold_d[tr]
    return [(np.flatnonzero(fd != j), np.flatnonzero(fd == j)) for j in np.unique(fd)]


def run_folds(factory, X, y, splits, fold_d=None):
    """Fit a fresh model on each split; return per-fold macro-F1/accuracy, fit times and out-of-fold predictions.

    With fold_d, the factory takes the inner spatial splits of that fold's training rows (stacking).
    """
    f1s, accs, times = [], [], []
    oof = np.full(len(y), -1, dtype="int8")
    for tr, va in splits:
        t = time.time()
        model = (factory(inner_splits(fold_d, tr)) if fold_d is not None else factory()).fit(X[tr], y[tr])
        times.append(time.time() - t)
        pred = model.predict(X[va])
        oof[va] = pred
        f1s.append(f1_score(y[va], pred, average="macro"))
        accs.append(accuracy_score(y[va], pred))
    return dict(f1=f1s, acc=accs, seconds=times, oof=oof)


def mean_std(v):
    return float(np.mean(v)), float(np.std(v))


# ------------------------------------------------------------------ one model, cached
def cache_file(name):
    return CACHE / f"{slug(name)}.joblib"


def evaluate_model(name, factory, data, splits, cv=True, fold_aware=False):
    """Spatial CV + refit on all dev rows + one score on the locked test blocks. Cached by model name.

    fold_aware: the factory takes a list of spatial splits (the stacking model needs them for its inner cv).
    """
    if cache_file(name).exists():
        log(f"cached: {name}")
        return joblib.load(cache_file(name))["result"]
    log(f"--- {name}")
    t0 = time.time()
    res = dict(name=name, mapable=name in MAPABLE, cv_macro_f1_mean=None, cv_macro_f1_std=None,
               cv_overall_accuracy_mean=None, cv_fold_scores=None, cv_fit_seconds_mean=None)
    oof = None
    if cv:
        r = run_folds(factory, data["Xd"], data["yd"], splits, data["fold_d"] if fold_aware else None)
        m, s = mean_std(r["f1"])
        res.update(cv_macro_f1_mean=m, cv_macro_f1_std=s, cv_overall_accuracy_mean=float(np.mean(r["acc"])),
                   cv_fold_scores=[float(v) for v in r["f1"]], cv_fit_seconds_mean=float(np.mean(r["seconds"])))
        oof = r["oof"]
        log(f"    spatial CV macro-F1 {m:.4f} +- {s:.4f}  ({np.mean(r['seconds']):.0f}s per fit)")
    t = time.time()
    model = (factory(splits) if fold_aware else factory()).fit(data["Xd"], data["yd"])
    res["fit_seconds"] = float(time.time() - t)
    pred = model.predict(data["Xt"])
    proba = model.predict_proba(data["Xt"]).astype("float32") if hasattr(model, "predict_proba") else None
    sc = score_all(data["yt"], pred, proba)
    res.update({f"test_{k}": v for k, v in sc.items()})
    log(f"    locked test macro-F1 {sc['macro_f1']:.4f}  acc {sc['overall_accuracy']:.4f}  [{time.time() - t0:.0f}s total]")
    res["total_seconds"] = float(time.time() - t0)
    joblib.dump(dict(result=res, oof=oof, test_pred=pred.astype("int8"), test_proba=proba), cache_file(name))
    if name not in BIG_MODELS:
        joblib.dump(model, MODEL_DIR / f"{slug(name)}.joblib")
    return res


def get_model(name, factory, data):
    """Load a saved model, or refit it on all dev rows (forests are not saved to keep the disk small)."""
    path = MODEL_DIR / f"{slug(name)}.joblib"
    if path.exists():
        return joblib.load(path)
    log(f"refitting {name} to save it")
    return factory().fit(data["Xd"], data["yd"])


# ------------------------------------------------------------------ XGBoost tuning
# Values kept constant while the grid varies only learning_rate x max_depth x min_child_weight.
GRID_FIXED = dict(n_estimators=1000, subsample=0.8, colsample_bytree=0.8, reg_alpha=0.01, reg_lambda=1.0, gamma=0.0)
GRID_AXES = dict(learning_rate=[0.03, 0.06, 0.1, 0.2, 0.3], max_depth=[3, 4, 6, 8, 10], min_child_weight=[1.0, 5.0])  # 5*5*2 = 50


def grid_configs():
    """The true grid: 5 learning rates x 5 depths x 2 minimum child weights = 50 combinations."""
    return [dict(GRID_FIXED, learning_rate=lr, max_depth=d, min_child_weight=mcw)
            for lr in GRID_AXES["learning_rate"] for d in GRID_AXES["max_depth"] for mcw in GRID_AXES["min_child_weight"]]


def random_configs(n, seed=C.SEED):
    """n random draws from the search space (the same space Optuna searches)."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        out.append(dict(
            n_estimators=int(rng.integers(200, 1001)),
            learning_rate=float(np.exp(rng.uniform(np.log(0.02), np.log(0.3)))),
            max_depth=int(rng.integers(3, 11)),
            min_child_weight=float(rng.uniform(1, 10)),
            subsample=float(rng.uniform(0.6, 1.0)),
            colsample_bytree=float(rng.uniform(0.5, 1.0)),
            reg_alpha=float(np.exp(rng.uniform(np.log(1e-3), np.log(10)))),
            reg_lambda=float(np.exp(rng.uniform(np.log(1e-3), np.log(10)))),
            gamma=float(rng.uniform(0, 5))))
    return out


def eval_config(params, data, splits, threads):
    """Score one XGBoost configuration: mean macro-F1 over the 5 spatial folds, early stopping on each val fold."""
    t = time.time()
    scores, iters = [], []
    for tr, va in splits:
        model = M.BalancedXGB(**M.xgb_params(threads, early_stopping_rounds=50, **params))
        model.fit(data["Xd"][tr], data["yd"][tr], eval_set=[(data["Xd"][va], data["yd"][va])], verbose=False)
        scores.append(f1_score(data["yd"][va], model.predict(data["Xd"][va]), average="macro"))
        iters.append(int(model.best_iteration))
    return dict(score=float(np.mean(scores)), best_iterations=iters, seconds=float(time.time() - t))


def read_jsonl(path):
    if not path.exists():
        return {}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return {r["eval"]: r for r in rows}


def run_listed_search(method, configs, data, splits, threads, deadline):
    """Grid or random search: evaluate each config once, appending every result to a JSONL so a restart skips it."""
    path = C.WORK_DIR / f"tuning_{method}.jsonl"
    done = read_jsonl(path)
    for i, cfg in enumerate(configs, start=1):
        if i in done:
            continue
        if deadline and time.time() > deadline:
            log(f"    {method}: time limit reached after {i - 1} evaluations")
            break
        r = eval_config(cfg, data, splits, threads)
        done[i] = dict(eval=i, params=cfg, **r)
        with open(path, "a") as fh:
            fh.write(json.dumps(done[i]) + "\n")
        best = max(v["score"] for v in done.values())
        log(f"    {method} {i:2d}/{len(configs)} score {r['score']:.4f} best {best:.4f} ({r['seconds']:.0f}s)")
    return [done[k] for k in sorted(done)]


def run_optuna(n_evals, data, splits, threads, deadline):
    storage = f"sqlite:///{C.WORK_DIR / 'optuna_xgb.db'}"
    study = optuna.create_study(study_name="xgb_lulc", storage=storage, load_if_exists=True, direction="maximize",
                                sampler=optuna.samplers.TPESampler(seed=C.SEED), pruner=optuna.pruners.NopPruner())
    done = [t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE]

    def objective(trial):
        params = dict(
            n_estimators=trial.suggest_int("n_estimators", 200, 1000),     # upper cap; early stopping decides
            learning_rate=trial.suggest_float("learning_rate", 0.02, 0.3, log=True),
            max_depth=trial.suggest_int("max_depth", 3, 10),
            min_child_weight=trial.suggest_float("min_child_weight", 1, 10),
            subsample=trial.suggest_float("subsample", 0.6, 1.0),
            colsample_bytree=trial.suggest_float("colsample_bytree", 0.5, 1.0),
            reg_alpha=trial.suggest_float("reg_alpha", 1e-3, 10, log=True),
            reg_lambda=trial.suggest_float("reg_lambda", 1e-3, 10, log=True),
            gamma=trial.suggest_float("gamma", 0, 5))
        r = eval_config(params, data, splits, threads)
        trial.set_user_attr("best_iterations", r["best_iterations"])
        trial.set_user_attr("seconds", r["seconds"])
        return r["score"]

    def say(study, trial):
        log(f"    optuna {trial.number + 1:2d}/{n_evals} score {trial.value:.4f} best {study.best_value:.4f}")

    left = n_evals - len(done)
    timeout = max(1.0, deadline - time.time()) if deadline else None
    if left > 0:
        study.optimize(objective, n_trials=left, timeout=timeout, callbacks=[say])
    rows = []
    for i, t in enumerate([t for t in study.trials if t.state == optuna.trial.TrialState.COMPLETE], start=1):
        rows.append(dict(eval=i, params=t.params, score=float(t.value), best_iterations=t.user_attrs.get("best_iterations"),
                         seconds=float(t.user_attrs.get("seconds", 0.0))))
    return rows


def with_best_so_far(rows):
    best, out = -1.0, []
    for r in rows:
        best = max(best, r["score"])
        out.append(dict(eval=r["eval"], score=r["score"], best_so_far=best, seconds=r["seconds"], params=r["params"],
                        best_iterations=r.get("best_iterations")))
    return out


def tune_xgb(data, splits, n_evals, timeout_min, threads):
    """Run grid, random and Optuna at the same budget. Returns ({method: history}, best-config params, info)."""
    def deadline():
        return time.time() + timeout_min * 60 if timeout_min else None
    log(f"tuning: {n_evals} evaluations per method, each = 5 spatial folds with early stopping")
    grid = grid_configs()[:n_evals]
    runs = {"grid": run_listed_search("grid", grid, data, splits, threads, deadline()),
            "random": run_listed_search("random", random_configs(n_evals), data, splits, threads, deadline()),
            "optuna": run_optuna(n_evals, data, splits, threads, deadline())}
    history = {k: with_best_so_far(v) for k, v in runs.items()}
    best_method, best = max(((m, r) for m, rows in history.items() for r in rows), key=lambda x: x[1]["score"])
    params = dict(best["params"])
    params["n_estimators"] = max(50, int(round(np.mean(best["best_iterations"]))) + 1)
    info = dict(method=best_method, eval=best["eval"], score=best["score"],
                best_per_method={m: max(r["score"] for r in rows) if rows else None for m, rows in history.items()},
                seconds_per_method={m: float(sum(r["seconds"] for r in rows)) for m, rows in history.items()})
    log(f"best config: {best_method} #{best['eval']}, tuning-fold macro-F1 {best['score']:.4f}, n_estimators fixed to {params['n_estimators']}")
    return history, M.xgb_params(threads, **params), info


# ------------------------------------------------------------------ SVM tuning
def tune_svm(data, splits):
    """C x gamma grid on a 10,000-row subsample of the training folds, scored on the full validation folds."""
    path = C.WORK_DIR / "svm_tuning.json"
    done = json.loads(path.read_text()) if path.exists() else []
    seen = {(r["C"], str(r["gamma"])) for r in done}
    for c in (1, 10, 100):
        for g in ("scale", 0.01, 0.1):
            if (c, str(g)) in seen:
                continue
            t = time.time()
            r = run_folds(lambda: M.SubsampleSVC(max_rows=10000, C=c, gamma=g), data["Xd"], data["yd"], splits)
            done.append(dict(C=c, gamma=g, score=float(np.mean(r["f1"]))))
            path.write_text(json.dumps(done))
            log(f"    svm C={c} gamma={g}: macro-F1 {np.mean(r['f1']):.4f} ({time.time() - t:.0f}s)")
    best = max(done, key=lambda r: r["score"])
    return done, dict(C=best["C"], gamma=best["gamma"])


# ------------------------------------------------------------------ validation schemes
def leave_one_block_out(factory, data, n_rows=10000):
    """Hold out one 2 km block at a time on a 10,000-row stratified dev subsample (spatial analogue of leave-one-out)."""
    rng = np.random.default_rng(C.SEED)
    idx = M.stratified_subsample(data["yd"], n_rows, rng)
    X, y, blk = data["Xd"][idx], data["yd"][idx], data["block_d"][idx]
    f1s, accs, pooled = [], [], np.full(len(y), -1)
    blocks = np.unique(blk)
    for i, b in enumerate(blocks, start=1):
        va = blk == b
        tr = ~va
        if len(np.unique(y[tr])) < 5:
            continue
        pooled[va] = factory().fit(X[tr], y[tr]).predict(X[va])
        if va.sum() >= 10:                                  # a score on a handful of pixels is noise
            f1s.append(f1_score(y[va], pooled[va], average="macro"))
            accs.append(accuracy_score(y[va], pooled[va]))
        if i % 25 == 0:
            log(f"    leave-one-block-out {i}/{len(blocks)}")
    ok = pooled >= 0
    return f1s, accs, float(f1_score(y[ok], pooled[ok], average="macro"))


def validation_schemes(factory, tuned_res, data, splits, tuned_model):
    """Tuned XGBoost under seven ways of splitting. Each scheme is cached as soon as it is computed."""
    path = CACHE / "schemes.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    Xd, yd, seed = data["Xd"], data["yd"], C.SEED

    def row(name, f1s, accs, how, **extra):
        m, s = mean_std(f1s)
        cache[name] = dict(scheme=name, macro_f1_mean=m, macro_f1_std=s, overall_accuracy_mean=float(np.mean(accs)),
                           n_folds=len(f1s), how=how, **extra)
        path.write_text(json.dumps(cache))

    if "In-sample" not in cache:
        pred = tuned_model.predict(Xd)
        row("In-sample", [f1_score(yd, pred, average="macro")], [accuracy_score(yd, pred)], "scored on the training rows")
    if "Random holdout" not in cache:
        tr, va = train_test_split(np.arange(len(yd)), test_size=0.2, stratify=yd, random_state=seed)
        r = run_folds(factory, Xd, yd, [(tr, va)])
        row("Random holdout", r["f1"], r["acc"], "random 80/20 split of pixels")
    if "Random k-fold" not in cache:
        r = run_folds(factory, Xd, yd, list(KFold(5, shuffle=True, random_state=seed).split(Xd)))
        row("Random k-fold", r["f1"], r["acc"], "random pixels, 5 folds")
    if "Stratified k-fold" not in cache:
        r = run_folds(factory, Xd, yd, list(StratifiedKFold(5, shuffle=True, random_state=seed).split(Xd, yd)))
        row("Stratified k-fold", r["f1"], r["acc"], "random pixels, class shares kept, 5 folds")
    if "Leave-one-block-out" not in cache:
        f1s, accs, pooled = leave_one_block_out(factory, data)
        row("Leave-one-block-out", f1s, accs, "one 2 km block held out at a time, 10,000-row subsample; "
            "mean and std are over blocks with >= 10 rows", pooled_macro_f1=pooled)
    # same folds and the same fixed-tree model as the model table, so reuse those numbers
    cache["Spatial block k-fold"] = dict(scheme="Spatial block k-fold", macro_f1_mean=tuned_res["cv_macro_f1_mean"],
                                         macro_f1_std=tuned_res["cv_macro_f1_std"],
                                         overall_accuracy_mean=tuned_res["cv_overall_accuracy_mean"], n_folds=5,
                                         how="whole 2 km blocks, StratifiedGroupKFold")
    cache["Locked test blocks"] = dict(scheme="Locked test blocks", macro_f1_mean=tuned_res["test_macro_f1"], macro_f1_std=0.0,
                                       overall_accuracy_mean=tuned_res["test_overall_accuracy"], n_folds=1,
                                       how="20% of blocks, used once")
    order = ["In-sample", "Random holdout", "Random k-fold", "Stratified k-fold", "Spatial block k-fold",
             "Leave-one-block-out", "Locked test blocks"]
    path.write_text(json.dumps(cache))
    return [cache[k] for k in order]


def mcnemar(y, pred_a, pred_b):
    """Exact McNemar test on the discordant pairs (one model right, the other wrong)."""
    a_ok, b_ok = pred_a == y, pred_b == y
    only_a, only_b = int((a_ok & ~b_ok).sum()), int((~a_ok & b_ok).sum())
    n = only_a + only_b
    p = 1.0 if n == 0 else float(binomtest(only_a, n, 0.5).pvalue)
    return dict(only_first_correct=only_a, only_second_correct=only_b, p_value=p)


# ------------------------------------------------------------------ summaries of the final / linear models
def per_class_table(y, pred):
    p, r, f, s = precision_recall_fscore_support(y, pred, labels=range(5), zero_division=0)
    return [dict(**{"class": CODES[i]}, precision=round(float(p[i]), 3), recall=round(float(r[i]), 3),
                 f1=round(float(f[i]), 3), support=int(s[i])) for i in range(5)]


def thin(a, b, n=100):
    """Keep at most n evenly spaced points of a curve."""
    idx = np.unique(np.linspace(0, len(a) - 1, min(n, len(a))).astype(int))
    return [round(float(v), 4) for v in a[idx]], [round(float(v), 4) for v in b[idx]]


def curves(y, proba):
    """One-vs-rest ROC and precision-recall curves per class, each thinned to <= 100 points."""
    roc, pr = {}, {}
    for k, code in enumerate(CODES):
        pos = y == k
        if pos.sum() == 0 or pos.all():
            roc[code] = pr[code] = None
            continue
        fpr, tpr, _ = roc_curve(pos, proba[:, k])
        prec, rec, _ = precision_recall_curve(pos, proba[:, k])
        f, t = thin(fpr, tpr)
        r, p = thin(rec, prec)
        roc[code] = dict(auc=round(float(roc_auc_score(pos, proba[:, k])), 4), fpr=f, tpr=t)
        pr[code] = dict(ap=round(float(average_precision_score(pos, proba[:, k])), 4), recall=r, precision=p)
    return roc, pr


def logreg_summary():
    """Per-class count of non-zero coefficients for L1 vs L2 and the coefficient matrices (5 classes x 32 features)."""
    out, nonzero = {}, {}
    for key, name in (("l1", "Logistic regression (L1)"), ("l2", "Logistic regression (L2)")):
        coef = joblib.load(MODEL_DIR / f"{slug(name)}.joblib").named_steps["model"].coef_
        out[key] = np.round(coef, 5).tolist()
        nonzero[f"{key}_nonzero"] = {CODES[i]: int((np.abs(coef[i]) > 1e-8).sum()) for i in range(5)}
    return nonzero, dict(features=C.FEATURE_NAMES, classes=CODES, **out)


def choose_final(results):
    cv = {r["name"]: r["cv_macro_f1_mean"] for r in results if r["name"] in MAPABLE and r["cv_macro_f1_mean"] is not None}
    best = max(cv, key=cv.get)
    if best == VOTING and cv[VOTING] - cv[TUNED] < 0.005:
        log(f"Voting beats XGBoost by only {cv[VOTING] - cv[TUNED]:.4f} (< 0.005): keeping XGBoost (simpler)")
        best = TUNED
    return best, cv


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true", help="delete caches, tuning files and the Optuna study, start over")
    ap.add_argument("--evals", type=int, default=50, help="evaluations per tuning method (grid is capped at its 50 points)")
    ap.add_argument("--timeout-min", type=float, default=0, help="optional time limit per tuning method (0 = none)")
    ap.add_argument("--only-simple", action="store_true", help="skip tuned XGBoost, SVM tuning, voting and stacking")
    args = ap.parse_args()
    threads = C.threads()
    if args.force:
        shutil.rmtree(CACHE, ignore_errors=True)
        for f in list(C.WORK_DIR.glob("tuning_*.jsonl")) + [C.WORK_DIR / "optuna_xgb.db", C.WORK_DIR / "svm_tuning.json"]:
            f.unlink(missing_ok=True)
    CACHE.mkdir(exist_ok=True)
    MODEL_DIR.mkdir(exist_ok=True)

    data = load_data()
    splits = spatial_splits(data["fold_d"])
    check_splits(data["yd"], splits)
    log(f"dev rows {len(data['yd'])}, locked test rows {len(data['yt'])}, threads {threads}")

    factories = M.baseline_factories(threads)
    results = [evaluate_model(n, f, data, splits) for n, f in factories.items()]
    tuning = tuned = svm_rows = tuning_info = None
    if not args.only_simple:
        # 1. XGBoost tuning at equal budget, then the tuned model
        tuning, tuned, tuning_info = tune_xgb(data, splits, args.evals, args.timeout_min, threads)
        tuned_factory = lambda: M.BalancedXGB(**tuned)  # noqa: E731
        factories[TUNED] = tuned_factory
        results.append(evaluate_model(TUNED, tuned_factory, data, splits))
        # 2. SVM tuning on 10k rows, best one scored on 20k
        log("SVM tuning: C x gamma on a 10,000-row subsample")
        svm_rows, svm_best = tune_svm(data, splits)
        factories[SVM_TUNED] = lambda: M.SubsampleSVC(max_rows=20000, **svm_best)
        results.append(evaluate_model(SVM_TUNED, factories[SVM_TUNED], data, splits))
        # 3. ensembles
        factories[VOTING] = lambda: M.voting(tuned, threads)
        results.append(evaluate_model(VOTING, factories[VOTING], data, splits))
        factories[STACKING] = lambda cv_splits: M.stacking(tuned, threads, cv_splits, svm_best)
        results.append(evaluate_model(STACKING, factories[STACKING], data, splits, fold_aware=True))

    schemes = None
    if tuned is not None:
        tuned_res = next(r for r in results if r["name"] == TUNED)
        schemes = validation_schemes(tuned_factory, tuned_res, data, splits, get_model(TUNED, tuned_factory, data))
        for r in schemes:
            log(f"scheme {r['scheme']:22s} {r['macro_f1_mean']:.4f} +- {r['macro_f1_std']:.4f}")

    # --- final model, McNemar, summaries
    pool = [r for r in results if r["name"] in MAPABLE and r["cv_macro_f1_mean"] is not None]
    final_name, cv_table = choose_final(results) if tuned is not None else (max(pool, key=lambda r: r["cv_macro_f1_mean"])["name"], None)
    log(f"FINAL MAP MODEL: {final_name}")
    cached = {r["name"]: joblib.load(cache_file(r["name"])) for r in results}
    final = cached[final_name]
    saved, marker = C.WORK_DIR / "final_model.joblib", C.WORK_DIR / "final_model.name"
    if not (saved.exists() and marker.exists() and marker.read_text() == final_name):   # forests are big: refit only if needed
        joblib.dump(get_model(final_name, factories[final_name], data), saved)
        marker.write_text(final_name)
        log("saved final_model.joblib")

    mc = None
    if tuned is not None:
        others = [r for r in results if r["name"] != TUNED and not r["name"].startswith("XGBoost")
                  and r["cv_macro_f1_mean"] is not None]
        runner = max(others, key=lambda r: r["cv_macro_f1_mean"])["name"]
        mc = dict(first=TUNED, second=runner, **mcnemar(data["yt"], cached[TUNED]["test_pred"], cached[runner]["test_pred"]),
                  note="Exact McNemar on locked-test pixels. Neighbouring pixels are not independent, so p is optimistic.")
        log(f"McNemar {TUNED} vs {runner}: {mc}")

    yt, pred = data["yt"], final["test_pred"].astype("int64")
    roc, pr = curves(yt, final["test_proba"]) if final["test_proba"] is not None else (None, None)
    l1_l2, coefficients = logreg_summary()
    tuning_seconds = sum(r["seconds"] for rows in (tuning or {}).values() for r in rows)
    step_seconds = sum(r["total_seconds"] for r in results) + tuning_seconds
    C.record_timing("03_train", step_seconds)
    out = dict(
        final_model=final_name, classes=CODES, seed=C.SEED, n_dev_rows=int(len(data["yd"])), n_test_rows=int(len(yt)),
        models=results, validation_schemes=schemes, mcnemar=mc, selection_cv_macro_f1=cv_table,
        confusion_matrix=confusion_matrix(yt, pred, labels=range(5)).tolist(),
        per_class=per_class_table(yt, pred),
        roc=roc, pr=pr, roc_auc={k: (v["auc"] if v else None) for k, v in (roc or {}).items()},
        final_test_scores=score_all(yt, pred, final["test_proba"]),
        tuned_xgb_params=tuned, tuning=tuning, tuning_best=tuning_info,
        svm_tuning=svm_rows, l1_l2=l1_l2, logreg_coefficients=coefficients,
        dev_index=data["dev_index"].tolist(), test_index=data["test_index"].tolist(),
        oof_pred_final=final["oof"].astype(int).tolist() if final["oof"] is not None else None,
        test_pred_final=pred.tolist(), y_test=yt.tolist(),
        timings=dict(step_seconds=step_seconds, tuning_seconds=tuning_seconds,
                     per_model_seconds={r["name"]: r.get("total_seconds") for r in results}),
    )
    RESULTS.write_text(json.dumps(C.json_safe(out), indent=1))
    np.savez_compressed(C.WORK_DIR / "test_predictions.npz", y_test=yt,
                        **{slug(n): c["test_pred"] for n, c in cached.items()})
    if final["test_proba"] is not None:
        np.savez_compressed(C.WORK_DIR / "final_test_proba.npz", y_test=yt, proba=final["test_proba"])
    log(f"saved {RESULTS.name}; compute time of all steps {step_seconds / 60:.1f} min")


if __name__ == "__main__":
    main()
