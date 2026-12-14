"""Model definitions shared by 03_train.py, 04_explain.py and 05_predict.py.

The classes live here, not in a numbered script, so joblib can load saved models from any script.

Rules:
  * Tree models get raw features (a median imputer only fills holes; it does not rescale).
  * Distance/gradient models (logistic regression, SVM, MLP) are scaled inside a Pipeline,
    so the scaler learns from the training rows only.
  * XGBoost handles missing values itself and gets balanced sample weights.
"""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier, StackingClassifier, VotingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier
from sklearn.utils.class_weight import compute_sample_weight
from xgboost import XGBClassifier

SEED = 42


def imputer():
    return SimpleImputer(strategy="median", keep_empty_features=True)


def pipeline(estimator, scale: bool):
    steps = [("impute", imputer())]
    if scale:
        steps.append(("scale", StandardScaler()))
    steps.append(("model", estimator))
    return Pipeline(steps)


class BalancedXGB(XGBClassifier):
    """XGBClassifier that always trains with balanced sample weights.

    Computing the weights inside fit() lets the model sit inside voting/stacking ensembles
    and cross-validation loops without any special handling.
    """

    def fit(self, X, y, **kwargs):
        if kwargs.get("sample_weight") is None:
            kwargs["sample_weight"] = compute_sample_weight("balanced", y)
        return super().fit(X, y, **kwargs)


class SubsampleSVC(ClassifierMixin, BaseEstimator):
    """RBF SVM that trains on a stratified subsample of at most `max_rows` rows.

    An RBF SVM scales with the square of the row count, so the full-size model trains it on 20,000 rows.
    There is no probability output (it would need an extra internal cross-validation);
    ensembles use its decision_function instead.
    """

    def __init__(self, max_rows=20000, scale=True, C=1.0, gamma="scale", seed=SEED):
        self.max_rows = max_rows
        self.scale = scale
        self.C = C
        self.gamma = gamma
        self.seed = seed

    def fit(self, X, y):
        rng = np.random.default_rng(self.seed)
        idx = np.arange(len(y))
        if len(y) > self.max_rows:
            idx = stratified_subsample(y, self.max_rows, rng)
        svc = SVC(kernel="rbf", C=self.C, gamma=self.gamma, class_weight="balanced", cache_size=500)
        self.pipe_ = pipeline(svc, scale=self.scale).fit(X[idx], y[idx])
        self.classes_ = self.pipe_.classes_
        return self

    def predict(self, X):
        return self.pipe_.predict(X)

    def decision_function(self, X):
        return self.pipe_.decision_function(X)


def stratified_subsample(y, n_total, rng):
    """Indices of about n_total rows with the same class shares as y."""
    classes, counts = np.unique(y, return_counts=True)
    take = np.maximum(1, np.round(counts / counts.sum() * n_total).astype(int))
    picks = [rng.choice(np.flatnonzero(y == c), size=min(t, n), replace=False)
             for c, n, t in zip(classes, counts, take)]
    return np.sort(np.concatenate(picks))


# ------------------------------------------------------------------ factories (one fresh model per call)
def xgb_params(threads, **overrides):
    params = dict(objective="multi:softprob", eval_metric="mlogloss", tree_method="hist",
                  n_jobs=threads, random_state=SEED)
    params.update(overrides)
    return params


def rf(threads, criterion="gini"):
    est = RandomForestClassifier(n_estimators=300, criterion=criterion, class_weight="balanced",
                                 n_jobs=threads, random_state=SEED)
    return pipeline(est, scale=False)


def extra_trees(threads):
    est = ExtraTreesClassifier(n_estimators=300, class_weight="balanced", n_jobs=threads, random_state=SEED)
    return pipeline(est, scale=False)


def mlp():
    est = MLPClassifier(hidden_layer_sizes=(64, 32), early_stopping=True, max_iter=300, random_state=SEED)
    return pipeline(est, scale=True)


def voting(tuned_xgb_params, threads):
    return VotingClassifier(
        [("xgb", BalancedXGB(**tuned_xgb_params)), ("rf", rf(threads)), ("mlp", mlp())],
        voting="soft")


def stacking(tuned_xgb_params, threads, splits, svm_params=None):
    """Members -> logistic regression. `splits` is the precomputed spatial fold list, used as `cv`.

    svm_params: the tuned C and gamma of the RBF SVM; the SVM trains on at most 8,000 rows here.
    """
    members = [("xgb", BalancedXGB(**tuned_xgb_params)), ("rf", rf(threads)),
               ("svm", SubsampleSVC(max_rows=8000, **(svm_params or {}))), ("mlp", mlp())]
    return StackingClassifier(members, final_estimator=LogisticRegression(max_iter=1000),
                              cv=splits, stack_method="auto", n_jobs=1)


def decision_tree(criterion):
    est = DecisionTreeClassifier(criterion=criterion, max_depth=15, class_weight="balanced", random_state=SEED)
    return pipeline(est, scale=False)


def baseline_factories(threads):
    """name -> zero-argument factory for the simple models (everything except the tuned XGBoost family)."""
    return {
        "Majority class": lambda: DummyClassifier(strategy="prior"),
        "Logistic regression (L2)": lambda: pipeline(
            LogisticRegression(penalty="l2", solver="saga", tol=1e-3, max_iter=500, class_weight="balanced"), True),
        "Logistic regression (L1)": lambda: pipeline(
            LogisticRegression(penalty="l1", solver="saga", tol=1e-3, max_iter=500, class_weight="balanced"), True),
        "Decision Tree (gini)": lambda: decision_tree("gini"),
        "Decision Tree (entropy)": lambda: decision_tree("entropy"),
        "Random Forest (gini)": lambda: rf(threads, "gini"),
        "Random Forest (entropy)": lambda: rf(threads, "entropy"),
        "ExtraTrees": lambda: extra_trees(threads),
        "XGBoost (default)": lambda: BalancedXGB(**xgb_params(threads)),
        "XGBoost (scaled features)": lambda: pipeline(BalancedXGB(**xgb_params(threads)), scale=True),
        "RBF SVM (scaled)": lambda: SubsampleSVC(max_rows=20000, scale=True),
        "RBF SVM (raw features)": lambda: SubsampleSVC(max_rows=20000, scale=False),
        # "RBF SVM (tuned)" is added by 03_train.py after the C/gamma search
        "MLP": mlp,
    }
