"""Matplotlib figures for the report, drawn from train_results.json (used by 06_change_and_area.py).

Class colours come from common.CLASS_COLORS; change colours are defined in this module.
"""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import ListedColormap  # noqa: E402
from sklearn.metrics import auc, precision_recall_curve, roc_curve  # noqa: E402

import common as C  # noqa: E402

BLUE, ORANGE, GREY = "#257de0", "#e8852b", "#9aa0a6"
CHANGE_COLORS = dict(crop_to_built="#e31a1c", other_to_built="#fd8d3c", other="#969696", uncertain="#d9d9d9")


def save(fig, name):
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / name, dpi=150)
    plt.close(fig)


def confusion_figure(cm, name="confusion_matrix.png"):
    cm = np.asarray(cm, dtype=float)
    share = cm / np.maximum(cm.sum(axis=1, keepdims=True), 1)
    fig, ax = plt.subplots(figsize=(6, 5))
    im = ax.imshow(share, cmap="Blues", vmin=0, vmax=1)
    for i in range(5):
        for j in range(5):
            ax.text(j, i, f"{share[i, j] * 100:.0f}%\n({int(cm[i, j])})", ha="center", va="center", fontsize=8,
                    color="white" if share[i, j] > 0.55 else "black")
    ax.set_xticks(range(5), C.CLASS_NAMES, rotation=30)
    ax.set_yticks(range(5), C.CLASS_NAMES)
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Reference (WorldCover, locked test blocks)")
    ax.set_title("Confusion matrix, row-normalised")
    fig.colorbar(im, ax=ax, fraction=0.046)
    save(fig, name)


def schemes_figure(schemes, name="validation_schemes.png"):
    if not schemes:
        return
    fig, ax = plt.subplots(figsize=(8, 4.5))
    labels = [r["scheme"] for r in schemes]
    colours = [BLUE if ("Spatial" in s or "Locked" in s) else GREY for s in labels]
    ax.bar(labels, [r["macro_f1_mean"] for r in schemes], yerr=[r["macro_f1_std"] for r in schemes],
           color=colours, capsize=3)
    ax.set_ylabel("Macro-F1")
    ax.set_ylim(0, 1.02)
    ax.set_title("Tuned XGBoost under each validation scheme (blue = whole blocks held out)")
    plt.setp(ax.get_xticklabels(), rotation=25, ha="right")
    save(fig, name)


def models_figure(models, name="model_comparison.png"):
    fig, ax = plt.subplots(figsize=(11, 5))
    x = np.arange(len(models))
    cv = [m["cv_macro_f1_mean"] if m["cv_macro_f1_mean"] is not None else 0 for m in models]
    err = [m["cv_macro_f1_std"] or 0 for m in models]
    ax.bar(x - 0.2, cv, 0.4, yerr=err, color=BLUE, capsize=2, label="Spatial CV (mean of 5 folds)")
    ax.bar(x + 0.2, [m["test_macro_f1"] for m in models], 0.4, color=ORANGE, label="Locked test blocks")
    ax.set_xticks(x, [m["name"] for m in models], rotation=40, ha="right")
    ax.set_ylabel("Macro-F1")
    ax.set_ylim(0, 1.02)
    ax.legend(loc="lower right")
    ax.set_title("Models compared (no CV bar = scored on the test blocks only)")
    save(fig, name)


def roc_pr_figure(y, proba, name="roc_pr.png"):
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.8))
    for k, code in enumerate(C.CLASS_CODES):
        pos = y == k
        if pos.sum() == 0 or pos.all():
            continue
        fpr, tpr, _ = roc_curve(pos, proba[:, k])
        axes[0].plot(fpr, tpr, color=C.CLASS_COLORS[k], label=f"{C.CLASS_NAMES[k]} (AUC {auc(fpr, tpr):.3f})")
        p, r, _ = precision_recall_curve(pos, proba[:, k])
        axes[1].plot(r, p, color=C.CLASS_COLORS[k], label=C.CLASS_NAMES[k])
    axes[0].plot([0, 1], [0, 1], color=GREY, ls="--")
    axes[0].set(xlabel="False positive rate", ylabel="True positive rate", title="ROC, one class vs the rest")
    axes[1].set(xlabel="Recall", ylabel="Precision", title="Precision-recall, one class vs the rest")
    axes[0].legend(loc="lower right")
    axes[1].legend(loc="lower left")
    save(fig, name)


def tuning_figure(tuning, name="tuning_comparison.png"):
    """Best score so far against evaluations used, for grid, random and Optuna."""
    if not tuning:
        return
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    colours = dict(grid=GREY, random=ORANGE, optuna=BLUE)
    for method, rows in tuning.items():
        if rows:
            ax.step([r["eval"] for r in rows], [r["best_so_far"] for r in rows], where="post", color=colours[method],
                    lw=2, label=f"{method} (best {rows[-1]['best_so_far']:.4f})")
            ax.scatter([r["eval"] for r in rows], [r["score"] for r in rows], color=colours[method], s=10, alpha=0.4)
    ax.set(xlabel="Evaluations used", ylabel="Spatial-CV macro-F1", title="XGBoost tuning at equal budget (dots = single evaluations)")
    ax.legend(loc="lower right")
    save(fig, name)


def logreg_figure(coefs, name="logreg_l1_vs_l2.png"):
    """Coefficient heatmaps of the L1 and L2 logistic regressions (L1 sets many exactly to zero)."""
    if not coefs:
        return
    fig, axes = plt.subplots(1, 2, figsize=(14, 4.2), sharey=True)
    vmax = max(np.abs(np.array(coefs["l1"])).max(), np.abs(np.array(coefs["l2"])).max())
    for ax, key in zip(axes, ("l1", "l2")):
        im = ax.imshow(np.array(coefs[key]), cmap="RdBu_r", vmin=-vmax, vmax=vmax, aspect="auto")
        ax.set_xticks(range(len(coefs["features"])), coefs["features"], rotation=90, fontsize=6)
        ax.set_title(f"{key.upper()} logistic regression coefficients (standardised features)")
    axes[0].set_yticks(range(5), C.CLASS_NAMES)
    fig.colorbar(im, ax=axes, fraction=0.02)
    fig.savefig(C.FIG_DIR / name, dpi=150, bbox_inches="tight")
    plt.close(fig)


def class_maps_figure(maps, name="class_maps.png"):
    """maps: {year: down-sampled class array}. One panel per year with a shared legend."""
    cmap = ListedColormap(["#ffffff"] + C.CLASS_COLORS)
    fig, axes = plt.subplots(1, len(maps), figsize=(6 * len(maps), 6))
    for ax, (year, arr) in zip(np.atleast_1d(axes), maps.items()):
        ax.imshow(arr, cmap=cmap, vmin=0, vmax=5, interpolation="nearest")
        ax.set_title(f"Land cover {year}")
        ax.axis("off")
    np.atleast_1d(axes)[0].legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in C.CLASS_COLORS], C.CLASS_NAMES,
                                  loc="lower left", fontsize=8)
    save(fig, name)


def transitions_figure(rows, name="transitions.png", top=12):
    """rows: list of dicts with from_class, to_class, km2_confident. Bars sorted by area."""
    rows = sorted(rows, key=lambda r: -r["km2_confident"])[:top]
    fig, ax = plt.subplots(figsize=(8, 4.8))
    labels = [f"{r['from_class']} -> {r['to_class']}" + (" (possible construction)" if (r['from_class'], r['to_class']) == ("crop", "bare") else "")
              for r in rows][::-1]
    colours = [CHANGE_COLORS["crop_to_built"] if (r["from_class"], r["to_class"]) == ("crop", "built")
               else CHANGE_COLORS["other_to_built"] if r["to_class"] == "built"
               else "#b8860b" if (r["from_class"], r["to_class"]) == ("crop", "bare") else CHANGE_COLORS["other"]
               for r in rows][::-1]
    ax.barh(labels, [r["km2_confident"] for r in rows][::-1], color=colours)
    ax.set_xlabel("km2 (pixel count, confident change only)")
    ax.set_title(f"Largest class transitions {C.BASELINE_YEAR} -> {C.FINAL_YEAR}")
    save(fig, name)


def class_map_figure(arr, year, name):
    """arr: class raster already down-sampled for plotting; 0 = no data (white)."""
    cmap = ListedColormap(["#ffffff"] + C.CLASS_COLORS)
    fig, ax = plt.subplots(figsize=(7, 7))
    ax.imshow(arr, cmap=cmap, vmin=0, vmax=5, interpolation="nearest")
    ax.set_title(f"Land cover {year}")
    ax.axis("off")
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in C.CLASS_COLORS]
    ax.legend(handles, C.CLASS_NAMES, loc="lower left", fontsize=8)
    save(fig, name)


def change_map_figure(code, name="change_map.png"):
    """code: down-sampled change raster (from*10+to, 255 uncertain, 0 none)."""
    img = np.zeros(code.shape, dtype="uint8")                  # 0 none
    img[code == 255] = 4
    other = (code > 0) & (code != 255)
    img[other] = 3
    img[other & (code % 10 == 1)] = 2                          # to built-up
    img[code == 21] = 1                                        # crop -> built
    cmap = ListedColormap(["#f4f4f4", CHANGE_COLORS["crop_to_built"], CHANGE_COLORS["other_to_built"],
                           CHANGE_COLORS["other"], CHANGE_COLORS["uncertain"]])
    fig, ax = plt.subplots(figsize=(7, 7))
    ax.imshow(img, cmap=cmap, vmin=0, vmax=4, interpolation="nearest")
    ax.set_title(f"Change {C.BASELINE_YEAR} -> {C.FINAL_YEAR}")
    ax.axis("off")
    labels = ["No change", "Cropland -> built-up", "Other -> built-up", "Any other change", "Uncertain change"]
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in cmap.colors], labels, loc="lower left", fontsize=8)
    save(fig, name)
