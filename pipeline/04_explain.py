"""Step 4: explain the model.

  * Feature importance for the tuned XGBoost: gain importance (what the trees used) next to
    permutation importance on the locked test blocks (what the score really depends on).
  * SHAP (TreeExplainer) on 2,000 test pixels: a beeswarm summary for the built-up class and
    waterfall plots for one correct and one wrong built-up prediction.
  * Unsupervised companion analysis on a 5,000-row stratified subsample of the standardised
    features: PCA, t-SNE, K-Means (k=5), Ward linkage (k=5) and DBSCAN, scored with the silhouette
    and the adjusted Rand index against the WorldCover labels. Extension: NMF (k = 4, 5, 6 non-negative
    "endmember" spectra of the 2021 reflectance bands) and FastICA, compared with PCA.

Needs 03_train.py to have run. Output: data/work/explain_results.json and PNG figures in data/outputs/figures/.

    python 04_explain.py [--force]
"""
from __future__ import annotations

import argparse
import json
import time

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.cluster import DBSCAN, AgglomerativeClustering, KMeans  # noqa: E402
from scipy.stats import kurtosis  # noqa: E402
from sklearn.decomposition import NMF, PCA, FastICA  # noqa: E402
from sklearn.impute import SimpleImputer  # noqa: E402
from sklearn.inspection import permutation_importance  # noqa: E402
from sklearn.manifold import TSNE  # noqa: E402
from sklearn.metrics import adjusted_rand_score, silhouette_score  # noqa: E402
from sklearn.neighbors import NearestNeighbors  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

import common as C  # noqa: E402
import models as M  # noqa: E402

C.limit_threads()
log = C.log
OUT_JSON = C.WORK_DIR / "explain_results.json"
BUILT = 0                       # class index of built-up
NAMES = C.FEATURE_NAMES


def load():
    d = np.load(C.WORK_DIR / "sample_2021.npz")
    model = joblib.load(C.WORK_DIR / "models" / "xgboost_tuned.joblib")
    t = d["is_test"]
    return (d["X"][~t], d["y"][~t].astype(int) - 1, d["X"][t], d["y"][t].astype(int) - 1), model


# ------------------------------------------------------------------ importance
def gain_importance(model):
    """Gain per feature from the booster, as a share of the total. Features never used get 0."""
    raw = model.get_booster().get_score(importance_type="gain")      # keys 'f0'..'f31'
    gain = np.array([raw.get(f"f{i}", 0.0) for i in range(len(NAMES))])
    return gain / gain.sum()


def importance_figure(gain, perm_mean, perm_std, top):
    order = top[::-1]
    fig, axes = plt.subplots(1, 2, figsize=(11, 6), sharey=True)
    axes[0].barh([NAMES[i] for i in order], gain[order], color="#257de0")
    axes[0].set_title("Gain importance (share of total)")
    axes[1].barh([NAMES[i] for i in order], perm_mean[order], xerr=perm_std[order], color="#e8852b")
    axes[1].set_title("Permutation importance (macro-F1 drop, test blocks)")
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "importance_gain_vs_permutation.png", dpi=150)
    plt.close(fig)


def importance_section(model, Xt, yt):
    t = time.time()
    gain = gain_importance(model)
    perm = permutation_importance(model, Xt, yt, scoring="f1_macro", n_repeats=5, random_state=C.SEED,
                                  n_jobs=C.threads())
    # rank by permutation importance (the more trustworthy of the two), show the top 15
    top = np.argsort(perm.importances_mean)[::-1][:15]
    importance_figure(gain, perm.importances_mean, perm.importances_std, top)
    rows = [dict(feature=NAMES[i], gain=float(gain[i]), permutation_mean=float(perm.importances_mean[i]),
                 permutation_std=float(perm.importances_std[i]),
                 gain_rank=int((gain > gain[i]).sum() + 1)) for i in top]
    log(f"importance done in {time.time() - t:.0f}s; top 5 by permutation: {[r['feature'] for r in rows[:5]]}")
    return rows


# ------------------------------------------------------------------ SHAP
def class_values(sv, k):
    """SHAP values (n, features) for class k, whatever shape this shap version returns.

    shap >= 0.45 gives one array (n, features, classes); older versions gave a list of (n, features).
    """
    if isinstance(sv, list):
        return np.asarray(sv[k])
    sv = np.asarray(sv)
    return sv[:, :, k] if sv.ndim == 3 else sv


def base_value(explainer, k):
    ev = np.atleast_1d(explainer.expected_value)
    return float(ev[k])


def shap_section(model, Xt, yt):
    import shap
    t = time.time()
    rng = np.random.default_rng(C.SEED)
    idx = np.sort(rng.choice(len(yt), size=min(2000, len(yt)), replace=False))
    X, y = Xt[idx], yt[idx]
    pred = model.predict(X)
    explainer = shap.TreeExplainer(model.get_booster())
    vals = class_values(explainer.shap_values(X), BUILT)

    plt.figure()
    shap.summary_plot(vals, X, feature_names=NAMES, max_display=15, show=False)
    plt.title("SHAP: what pushes a pixel towards built-up")
    plt.tight_layout()
    plt.savefig(C.FIG_DIR / "shap_summary_built.png", dpi=150, bbox_inches="tight")
    plt.close()

    def waterfall(i, title, name):
        exp = shap.Explanation(values=vals[i], base_values=base_value(explainer, BUILT), data=X[i], feature_names=NAMES)
        plt.figure()
        shap.plots.waterfall(exp, max_display=12, show=False)
        plt.title(title, fontsize=10)
        plt.savefig(C.FIG_DIR / name, dpi=150, bbox_inches="tight")
        plt.close()

    right = np.flatnonzero((y == BUILT) & (pred == BUILT))
    wrong = np.flatnonzero((pred == BUILT) & (y != BUILT))                  # called built-up, was not
    wrong_kind = "predicted built-up, reference says otherwise"
    if len(wrong) == 0:
        wrong = np.flatnonzero((y == BUILT) & (pred != BUILT))              # built-up that was missed
        wrong_kind = "reference built-up, predicted otherwise"
    picked = {}
    if len(right):
        waterfall(right[0], "Correct built-up prediction", "shap_waterfall_correct.png")
        picked["correct_test_row"] = int(idx[right[0]])
    if len(wrong):
        waterfall(wrong[0], f"Wrong built-up prediction ({wrong_kind})", "shap_waterfall_wrong.png")
        picked["wrong_test_row"] = int(idx[wrong[0]])
        picked["wrong_kind"] = wrong_kind
    mean_abs = np.abs(vals).mean(axis=0)
    top = np.argsort(mean_abs)[::-1][:15]
    log(f"SHAP done in {time.time() - t:.0f}s on {len(idx)} pixels; top: {[NAMES[i] for i in top[:5]]}")
    return dict(n_pixels=int(len(idx)), mean_abs_shap_built=[dict(feature=NAMES[i], value=float(mean_abs[i])) for i in top],
                **picked)


# ------------------------------------------------------------------ unsupervised
def stratified_rows(y, per_class, rng):
    return np.sort(np.concatenate([rng.choice(np.flatnonzero(y == c), size=min(per_class, int((y == c).sum())), replace=False)
                                   for c in np.unique(y)]))


def scatter(ax, xy, labels, title, palette=None):
    for lab in np.unique(labels):
        m = labels == lab
        colour = palette[lab] if palette is not None and lab >= 0 else ("#cccccc" if lab < 0 else None)
        ax.scatter(xy[m, 0], xy[m, 1], s=4, alpha=0.6, color=colour, label=str(lab))
    ax.set_title(title)
    ax.set_xticks([])
    ax.set_yticks([])


def cluster_score(Z, labels, truth):
    """Silhouette (noise excluded) and adjusted Rand index against the WorldCover classes."""
    keep = labels >= 0
    n_clusters = len(set(labels[keep].tolist()))
    sil = float(silhouette_score(Z[keep], labels[keep])) if n_clusters >= 2 and keep.sum() > n_clusters else None
    return dict(n_clusters=n_clusters, n_noise=int((~keep).sum()), noise_share=float((~keep).mean()), silhouette=sil,
                ari=float(adjusted_rand_score(truth, labels)))


def nmf_section(Xd, yd, rows, truth):
    """NMF on the 20 non-negative reflectance bands (both seasons): k = 4, 5, 6 'endmember' spectra.

    Each component is a spectrum; a pixel is a non-negative mix of them. If a component looks like built-up,
    vegetation or water spectra, NMF has found physically meaningful parts. The abundance argmax is compared
    with WorldCover through the adjusted Rand index.
    """
    X = np.clip(np.nan_to_num(Xd[rows, :20]), 0, None)
    per_k, kept = {}, None
    for k in (4, 5, 6):
        model = NMF(n_components=k, init="nndsvda", max_iter=600, random_state=C.SEED)
        W = model.fit_transform(X)
        per_k[str(k)] = dict(reconstruction_err=float(model.reconstruction_err_),
                             ari=float(adjusted_rand_score(truth, W.argmax(axis=1))))
        if k == 5:
            kept = (model.components_, W)
    comps, W = kept
    bands = C.BANDS
    fig, ax = plt.subplots(1, 2, figsize=(12, 4.5))
    for i, comp in enumerate(comps):
        ax[0].plot(range(10), comp[:10], marker="o", color=plt.cm.tab10(i), label=f"component {i + 1}")
        ax[0].plot(range(10), comp[10:], ls="--", color=plt.cm.tab10(i))
    ax[0].set_xticks(range(10), bands, rotation=45)
    ax[0].set_title("NMF components (k=5): solid season A, dashed season B")
    ax[0].legend(fontsize=8)
    share = np.array([W[truth == c].mean(axis=0) for c in range(5)])
    share = share / share.sum(axis=1, keepdims=True)
    im = ax[1].imshow(share, cmap="viridis")
    ax[1].set_yticks(range(5), C.CLASS_NAMES)
    ax[1].set_xticks(range(5), [f"comp {i + 1}" for i in range(5)])
    ax[1].set_title("Mean abundance share per WorldCover class")
    fig.colorbar(im, ax=ax[1], fraction=0.046)
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "nmf.png", dpi=150)
    plt.close(fig)
    return dict(k={k: v for k, v in per_k.items()}, plotted_k=5, **per_k["5"],
                class_abundance={C.CLASS_CODES[c]: [round(float(v), 3) for v in share[c]] for c in range(5)})


def ica_section(Z, truth, pcs_all):
    """FastICA (5 components) vs PCA (5 components): K-Means on each, scored against WorldCover.

    PCA finds uncorrelated directions of maximum variance; ICA finds statistically independent (non-Gaussian) ones.
    """
    ica = FastICA(n_components=5, whiten="unit-variance", max_iter=1000, random_state=C.SEED)
    S = ica.fit_transform(Z)
    km_ica = KMeans(n_clusters=5, n_init=10, random_state=C.SEED).fit_predict(S)
    km_pca = KMeans(n_clusters=5, n_init=10, random_state=C.SEED).fit_predict(pcs_all[:, :5])
    fig, ax = plt.subplots(figsize=(6, 5.5))
    scatter(ax, S[:, :2], truth, "FastICA: IC1 vs IC2, coloured by WorldCover class", C.CLASS_COLORS)
    ax.legend(handles=[plt.Line2D([], [], marker="o", ls="", color=C.CLASS_COLORS[i], label=C.CLASS_NAMES[i]) for i in range(5)])
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "ica.png", dpi=150)
    plt.close(fig)
    return dict(silhouette=float(silhouette_score(S, km_ica)), ari=float(adjusted_rand_score(truth, km_ica)),
                pca5_kmeans_silhouette=float(silhouette_score(pcs_all[:, :5], km_pca)),
                pca5_kmeans_ari=float(adjusted_rand_score(truth, km_pca)),
                kurtosis=[round(float(v), 2) for v in kurtosis(S, axis=0)])


def unsupervised_section(Xd, yd):
    t = time.time()
    rng = np.random.default_rng(C.SEED)
    rows = stratified_rows(yd, 1000, rng)                                  # up to 1,000 per class = 5,000 rows
    truth = yd[rows]
    Z = StandardScaler().fit_transform(SimpleImputer(strategy="median").fit_transform(Xd[rows]))
    palette = C.CLASS_COLORS

    pca = PCA(random_state=C.SEED).fit(Z)
    evr = pca.explained_variance_ratio_
    pcs_all = pca.transform(Z)
    pcs = pcs_all[:, :2]
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.5))
    ax[0].bar(range(1, 11), evr[:10], color="#257de0")
    ax[0].plot(range(1, 11), np.cumsum(evr[:10]), color="#e8852b", marker="o")
    ax[0].set_xlabel("Component")
    ax[0].set_ylabel("Explained variance ratio (bars) / cumulative (line)")
    scatter(ax[1], pcs, truth, "PC1 vs PC2, coloured by WorldCover class", palette)
    ax[1].legend(handles=[plt.Line2D([], [], marker="o", ls="", color=palette[i], label=C.CLASS_NAMES[i]) for i in range(5)])
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "pca.png", dpi=150)
    plt.close(fig)

    tsne = TSNE(n_components=2, perplexity=30, init="pca", random_state=C.SEED).fit_transform(Z)
    fig, ax = plt.subplots(figsize=(6, 5.5))
    scatter(ax, tsne, truth, "t-SNE of 5,000 pixels, coloured by WorldCover class", palette)
    ax.legend(handles=[plt.Line2D([], [], marker="o", ls="", color=palette[i], label=C.CLASS_NAMES[i]) for i in range(5)])
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "tsne.png", dpi=150)
    plt.close(fig)

    km = KMeans(n_clusters=5, n_init=10, random_state=C.SEED).fit_predict(Z)
    ward = AgglomerativeClustering(n_clusters=5, linkage="ward").fit_predict(Z)
    dist = NearestNeighbors(n_neighbors=11).fit(Z).kneighbors(Z)[0][:, 10]          # distance to the 10th neighbour
    eps = float(np.percentile(dist, 90))
    db = DBSCAN(eps=eps, min_samples=10).fit_predict(Z)

    fig, ax = plt.subplots(1, 4, figsize=(18, 4.5))
    scatter(ax[0], tsne, truth, "WorldCover classes", palette)
    for a, lab, name in zip(ax[1:], (km, ward, db), ("K-Means (k=5)", "Ward (k=5)", f"DBSCAN (eps={eps:.2f})")):
        scatter(a, tsne, lab, name, plt.cm.tab10.colors)
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "clusters_tsne.png", dpi=150)
    plt.close(fig)

    out = dict(n_rows=int(len(rows)), pca_explained=[float(v) for v in evr[:15]],
               pca_cumulative_10=float(np.cumsum(evr)[9]), dbscan_eps=eps,
               kmeans=cluster_score(Z, km, truth), ward=cluster_score(Z, ward, truth), dbscan=cluster_score(Z, db, truth),
               nmf=nmf_section(Xd, yd, rows, truth), ica=ica_section(Z, truth, pcs_all))
    log(f"unsupervised done in {time.time() - t:.0f}s: ARI kmeans {out['kmeans']['ari']:.3f}, "
        f"ward {out['ward']['ari']:.3f}, dbscan {out['dbscan']['ari']:.3f}, nmf {out['nmf']['ari']:.3f}, ica {out['ica']['ari']:.3f}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if OUT_JSON.exists() and not args.force:
        log("skip (exists)", OUT_JSON, "- use --force to rebuild")
        return
    t0 = time.time()
    (Xd, yd, Xt, yt), model = load()
    result = dict(feature_importance_top15=importance_section(model, Xt, yt),
                  shap=shap_section(model, Xt, yt), unsupervised=unsupervised_section(Xd, yd))
    C.record_timing("04_explain", time.time() - t0)
    OUT_JSON.write_text(json.dumps(C.json_safe(result), indent=1))
    log("saved", OUT_JSON)


if __name__ == "__main__":
    main()
