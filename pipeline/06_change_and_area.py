"""Step 6: change map, vector patches, reference points, validation blocks and metrics.json.

What this script does
  1. Smooths each class map with a 3x3 majority filter, then removes patches under 10 pixels (0.1 ha).
  2. Builds the change raster: transition code = from*10 + to for CONFIDENT change (winning probability
     >= 60 in both 2020 and 2024), 255 for uncertain change, 0 for no change.
  3. Vectorises confident change into patches (>= 0.5 ha, every transition type) with area and mean confidence.
  4. Writes transition_matrix.csv and class_area.csv (km2, counted from pixels).
  5. Draws the RING sample of reference points for hand labelling (Olofsson et al. 2014 design). The study area
     is a "core" (a central box, whose 550 R- points are drawn first) plus a "ring" (the rest of the area).
     Core strata are named plainly and are measured over the core only; ring strata are named ring_<name>,
     measured over AOI minus core, and get new points G-0001... (30 per stratum, 60 for ring_change_crop_to_built).
     All areas (classes, transitions, patches, strata) are counted inside the study area only.
  6. Writes validation_blocks.geojson (one 2 km polygon per sampled block) and metrics.json for the Validation page.
  7. Sanity checks: agreement of class_2021 with WorldCover on the locked test blocks, the share of
     pixels that flip 2020 -> 2021 -> 2024 and back, and the 20 largest cropland -> built-up patches
     (CSV, plus a PNG of true-colour chips for 2020 and 2024).
  8. Draws the report figures into data/outputs/figures/.

The core window is smoothed on its own and pasted into the smoothed full grid, so core maps and core
stratum areas do not depend on pixels outside the core.

Needs 02-05 to have run (04 is optional). The km2 numbers are PIXEL COUNTS, not the bias-corrected
area estimate, which needs the reference points to be labelled first.

    python 06_change_and_area.py [--force]
"""
from __future__ import annotations

import argparse
import csv
import json
import time

import geopandas as gpd
import numpy as np
import rasterio
from rasterio import features as rfeatures
from scipy import ndimage
from shapely.geometry import Point, box, shape
from sklearn.metrics import accuracy_score, f1_score

import common as C
import plots

C.limit_threads()
log = C.log
CODES = C.CLASS_CODES
PIXEL_M2 = C.RESOLUTION ** 2
CONFIDENCE = 60                      # percent
MIN_PATCH_M2 = 5_000                 # 0.5 ha
MAX_PATCHES_WARN = 60_000
UNCERTAIN = 255
CROP_TO_BUILT = 21


# ------------------------------------------------------------------ reading
def read_class(year, aoi):
    with rasterio.open(C.OUT_DIR / f"class_{year}.tif") as src:
        c = src.read(1)
    c[~aoi] = 0                                   # no data outside the study area
    return c


def read_max_prob(year):
    """Winning-class probability (0-100) per pixel, reading one band at a time."""
    best = None
    with rasterio.open(C.OUT_DIR / f"prob_{year}.tif") as src:
        for b in range(1, src.count + 1):
            band = src.read(b)
            best = band if best is None else np.maximum(best, band)
    return best


# ------------------------------------------------------------------ smoothing
def majority_filter(c):
    """3x3 majority vote per pixel; ties go to the pixel's own class. Pixels that were 0 stay 0."""
    best = np.full(c.shape, -1.0, dtype="float32")
    out = np.zeros_like(c)
    for k in range(1, len(CODES) + 1):
        is_k = (c == k).astype("float32")
        score = ndimage.uniform_filter(is_k, size=3, mode="nearest") + 1e-3 * is_k
        better = score > best
        out[better] = k
        best[better] = score[better]
    out[c == 0] = 0
    return out


def smooth_one(c):
    out = majority_filter(c)
    return rfeatures.sieve(out, size=10, connectivity=8, mask=(out > 0).astype("uint8"))


def smooth(c):
    """Smooth the full grid, then redo the core window alone so it does not depend on neighbours beyond the core edge."""
    out = smooth_one(c)
    sl = C.core_slices()
    out[sl] = smooth_one(c[sl])
    return out


# ------------------------------------------------------------------ change map
def change_raster(s0, s1, maxp0, maxp1):
    both = (s0 > 0) & (s1 > 0)
    changed = both & (s0 != s1)
    confident = (maxp0 >= CONFIDENCE) & (maxp1 >= CONFIDENCE)
    code = np.zeros(s0.shape, dtype="uint8")
    code[changed & ~confident] = UNCERTAIN
    ok = changed & confident
    code[ok] = (s0[ok] * 10 + s1[ok]).astype("uint8")
    return code, confident, both


# ------------------------------------------------------------------ patches
def label_patches(code, min_conf):
    """Connected components (8-neighbour) per transition code.

    Returns the component-id raster (0 = none) and per-component transition code, pixel count and summed confidence.
    """
    comp = np.zeros(code.shape, dtype="int32")
    trans_of, offset = [0], 0
    eight = np.ones((3, 3), dtype=int)
    for t in np.unique(code[(code > 0) & (code < UNCERTAIN)]):
        lab, n = ndimage.label(code == t, structure=eight)
        m = lab > 0
        comp[m] = lab[m] + offset
        trans_of += [int(t)] * n
        offset += n
    inside = comp > 0
    ids = comp[inside]
    count = np.bincount(ids, minlength=offset + 1)
    conf_sum = np.bincount(ids, weights=min_conf[inside], minlength=offset + 1)
    return comp, np.array(trans_of), count, conf_sum


def build_patches(code, min_conf, gb):
    comp, trans_of, count, conf_sum = label_patches(code, min_conf)
    keep = (count * PIXEL_M2 >= MIN_PATCH_M2)
    keep[0] = False
    kept = np.where(keep[comp], comp, 0).astype("int32")
    rows = []
    for geom, v in rfeatures.shapes(kept, mask=kept > 0, transform=gb.affine, connectivity=8):
        v = int(v)
        rows.append(dict(geometry=shape(geom), from_class=CODES[trans_of[v] // 10 - 1], to_class=CODES[trans_of[v] % 10 - 1],
                         mean_confidence=round(float(conf_sum[v] / count[v] / 100), 3), area_m2=float(count[v] * PIXEL_M2)))
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=C.CRS)


def write_geojson(gdf, path, columns):
    """Write EPSG:4326 GeoJSON; an empty frame still gives a valid empty FeatureCollection."""
    if len(gdf) == 0:
        path.write_text(json.dumps({"type": "FeatureCollection", "features": []}))
        return
    out = gdf.to_crs(4326)[columns + ["geometry"]]
    path.unlink(missing_ok=True)
    out.to_file(path, driver="GeoJSON", COORDINATE_PRECISION=6)


# ------------------------------------------------------------------ tables
NOTES = {("crop", "bare"): "possible construction (cleared land)"}


def transition_table(s0, s1, confident, both):
    pair = (s0[both].astype("int32") * 10 + s1[both])
    pair_conf = pair[confident[both]]
    n_all, n_conf = np.bincount(pair, minlength=56), np.bincount(pair_conf, minlength=56)
    rows = []
    for f in range(1, 6):
        for t in range(1, 6):
            rows.append(dict(from_class=CODES[f - 1], to_class=CODES[t - 1],
                             pixels_all=int(n_all[f * 10 + t]), km2_all=round(n_all[f * 10 + t] * PIXEL_M2 / 1e6, 4),
                             pixels_confident=int(n_conf[f * 10 + t]),
                             km2_confident=round(n_conf[f * 10 + t] * PIXEL_M2 / 1e6, 4),
                             note=NOTES.get((CODES[f - 1], CODES[t - 1]), "")))
    return rows


def class_areas(maps):
    return {str(y): {CODES[k - 1]: round(float((m == k).sum() * PIXEL_M2 / 1e6), 3) for k in range(1, 6)}
            for y, m in maps.items()}


def write_csv(path, rows):
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------------ reference points
B, F = C.BASELINE_YEAR, C.FINAL_YEAR


def code_text(v):
    """Class value 1-5 -> text code; 0 (no data) -> empty string."""
    return CODES[int(v) - 1] if v > 0 else ""


CORE_STRATA_N = {**{f"map2024_{c}": 50 for c in CODES}, "change_crop_to_built": 100, "stable_crop": 50,
                 "stable_built": 50, "other_change": 50, "stable_other": 50}
RING_STRATA_N = {f"ring_{k}": (60 if k == "change_crop_to_built" else 30) for k in CORE_STRATA_N}   # 330 points


def strata(s0, s1, code):
    """Stratum name -> bool mask over whatever arrays are given (no region applied). The strata partition the
    mapped area, which the area estimator of 08_area_estimate.py needs. Two designs: the 2024 map classes,
    and the change map. Names are the core names; the ring uses the same masks under "ring_" names."""
    both = (s0 > 0) & (s1 > 0)
    out = {f"map2024_{CODES[k - 1]}": s1 == k for k in range(1, 6)}
    out["change_crop_to_built"] = code == CROP_TO_BUILT
    out["stable_crop"] = both & (s0 == 2) & (s1 == 2)
    out["stable_built"] = both & (s0 == 1) & (s1 == 1)
    out["other_change"] = both & (s0 != s1) & (code != CROP_TO_BUILT)       # includes uncertain change
    out["stable_other"] = both & (s0 == s1) & (s0 != 1) & (s0 != 2)         # stable vegetation, bare, water
    return out


def stratum_areas(core_masks, ring_masks):
    """Mapped area of each stratum in km2 (pixel counts): the weights W_i of the area estimator.
    Core strata over the core window, ring strata over AOI minus core."""
    km2 = lambda m: round(float(m.sum() * PIXEL_M2 / 1e6), 4)  # noqa: E731
    return {**{n: km2(m) for n, m in core_masks.items()}, **{f"ring_{n}": km2(m) for n, m in ring_masks.items()}}


def draw_points(mask, n, rng, used):
    """n random pixels (flat indices) from mask that are not in `used` yet."""
    pool = np.flatnonzero(mask)
    if len(pool) == 0:
        return np.array([], dtype=np.int64)
    pick = rng.choice(pool, size=min(len(pool), n + len(used) + 50), replace=False)
    pick = pick[~np.isin(pick, list(used))][:n]
    used.update(pick.tolist())
    return pick


def reference_points(s0, s1, ring_masks, gb, seed=C.SEED):
    """Ring points only, ids G-0001...: the 550 core points (R-) already exist and must not be redrawn."""
    rng = np.random.default_rng(seed)
    used, rows = set(), []
    for name, mask in ring_masks.items():
        name, n = f"ring_{name}", RING_STRATA_N[f"ring_{name}"]
        flat = draw_points(mask, n, rng, used)
        if len(flat) < n:
            log(f"WARNING: stratum {name} has only {len(flat)} points (wanted {n})")
        r, c = np.divmod(flat, s0.shape[1])
        xs, ys = gb.affine * (c + 0.5, r + 0.5)
        for i in range(len(flat)):
            rows.append(dict(stratum=name, **{f"map_class_{B}": code_text(s0[r[i], c[i]]), f"map_class_{F}": code_text(s1[r[i], c[i]])},
                             geometry=Point(xs[i], ys[i])))
    for i, row in enumerate(rows, start=1):
        row["sample_id"] = f"G-{i:04d}"
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=C.CRS)


# ------------------------------------------------------------------ validation blocks
def validation_blocks(gb, train):
    """One polygon per sampled 2 km block with accuracy/macro-F1 from out-of-fold (dev) or test predictions."""
    d = np.load(C.WORK_DIR / "sample_2021.npz")
    pred = np.full(len(d["y"]), -1, dtype=int)
    pred[train["dev_index"]] = train["oof_pred_final"]
    pred[train["test_index"]] = train["test_pred_final"]
    y = d["y"].astype(int) - 1
    side = C.BLOCK_PX * C.RESOLUTION
    gb = C.core_geobox()                       # block ids count from the old grid's origin
    rows = []
    for b in np.unique(d["block"]):
        m = d["block"] == b
        br, bc = divmod(int(b), 100)
        x0 = gb.affine.c + bc * side
        y1 = gb.affine.f - br * side
        w = min(side, gb.width * C.RESOLUTION - bc * side)
        h = min(side, gb.height * C.RESOLUTION - br * side)
        rows.append(dict(block_id=f"B{br:02d}_{bc:02d}", fold=int(d["fold"][m][0]), n_test=int(m.sum()),
                         accuracy=round(float(accuracy_score(y[m], pred[m])), 3),
                         macro_f1=round(float(f1_score(y[m], pred[m], average="macro")), 3),
                         geometry=box(x0, y1 - h, x0 + w, y1)))
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=C.CRS)


# ------------------------------------------------------------------ sanity checks
def worldcover_agreement(c21):
    """class_2021 (raw, unsmoothed) against WorldCover 2021 inside the locked test blocks.

    Only pixels WorldCover maps to one of our 5 classes are compared. The model never saw these blocks.
    """
    d = np.load(C.WORK_DIR / "sample_2021.npz")
    in_test = np.zeros(c21.shape, dtype=bool)
    r0, c0, h, w = C.core_window()             # block ids count from the old grid's origin; stay inside the core
    for b in np.unique(d["block"][d["is_test"]]):
        br, bc = divmod(int(b), 100)
        in_test[r0 + br * C.BLOCK_PX:r0 + min((br + 1) * C.BLOCK_PX, h), c0 + bc * C.BLOCK_PX:c0 + min((bc + 1) * C.BLOCK_PX, w)] = True
    with rasterio.open(C.RAW_DIR / "worldcover_2021_grid.tif") as src:
        wc = C.remap_worldcover(src.read(1))
    use = in_test & (wc > 0) & (c21 > 0)
    ref, pred = wc[use], c21[use]
    per_class = {}
    for k in range(1, 6):
        tp = int(((ref == k) & (pred == k)).sum())
        n_ref, n_pred = int((ref == k).sum()), int((pred == k).sum())
        p, r = (tp / n_pred if n_pred else None), (tp / n_ref if n_ref else None)
        f = 2 * p * r / (p + r) if p and r else None
        per_class[CODES[k - 1]] = dict(precision=p, recall=r, f1=f, n_reference=n_ref)
    return dict(accuracy=float((ref == pred).mean()) if len(ref) else None, n_pixels=int(use.sum()), per_class=per_class)


def flip_stats(s0, s21, s1):
    """Share of pixels whose class goes A -> B -> A (baseline = final year but 2021 differs). Noise, not change."""
    valid = (s0 > 0) & (s21 > 0) & (s1 > 0)
    n = max(int(valid.sum()), 1)
    return {"flip_share": float((valid & (s0 == s1) & (s21 != s0)).sum() / n),
            f"changed_{B}_{C.TRAIN_YEAR}": float((valid & (s0 != s21)).sum() / n),
            f"changed_{C.TRAIN_YEAR}_{F}": float((valid & (s21 != s1)).sum() / n),
            f"changed_{B}_{F}": float((valid & (s0 != s1)).sum() / n), "n_valid": int(valid.sum())}


def largest_crop_to_built(patches, n=20):
    """The n largest cropland -> built-up patches (GeoDataFrame in UTM, sorted by area) and their table rows."""
    sel = patches[(patches.from_class == "crop") & (patches.to_class == "built")].nlargest(n, "area_m2").reset_index(drop=True)
    cent = sel.geometry.centroid
    ll = gpd.GeoSeries(cent, crs=C.CRS).to_crs(4326)
    rows = [{"rank": i + 1, "from": "crop", "to": "built", "area_ha": round(float(sel.area_m2[i]) / 1e4, 2),
             "lon": round(float(ll.x[i]), 6), "lat": round(float(ll.y[i]), 6),
             "mean_confidence": float(sel.mean_confidence[i])} for i in range(len(sel))]
    return sel, rows


def true_colour_chip(year, gb, cx, cy, size):
    """Season-A red/green/blue chip (size x size px) centred on (cx, cy) in UTM metres; returns (image, x_left, y_top)."""
    col0 = int(np.clip((cx - gb.affine.c) / C.RESOLUTION - size / 2, 0, gb.width - size))
    row0 = int(np.clip((gb.affine.f - cy) / C.RESOLUTION - size / 2, 0, gb.height - size))
    with rasterio.open(C.composite_path(year, "A")) as src:
        rgb = src.read([3, 2, 1], window=rasterio.windows.Window(col0, row0, size, size))   # red, green, blue
    img = np.clip(np.nan_to_num(rgb.transpose(1, 2, 0)) / 0.25, 0, 1) ** (1 / 1.4)
    return img, gb.affine.c + col0 * C.RESOLUTION, gb.affine.f - row0 * C.RESOLUTION


def patch_chips_figure(sel, gb, name="patch_chips.png"):
    """Grid of baseline | final-year true-colour chips for each of the largest crop -> built patches, outline in yellow."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if len(sel) == 0:
        return False
    ncol_pairs = 4
    nrows = int(np.ceil(len(sel) / ncol_pairs))
    fig, axes = plt.subplots(nrows, ncol_pairs * 2, figsize=(4 * ncol_pairs * 2 / 2 * 1.1, 2.2 * nrows * 1.2), squeeze=False)
    for ax in axes.ravel():
        ax.axis("off")
    for i, row in sel.iterrows():
        x0, y0, x1, y1 = row.geometry.bounds
        size = int(np.clip(np.ceil(max(x1 - x0, y1 - y0) / C.RESOLUTION * 1.8), 64, 200))
        r, c = divmod(i, ncol_pairs)
        for j, year in enumerate((B, F)):
            img, xl, yt = true_colour_chip(year, gb, (x0 + x1) / 2, (y0 + y1) / 2, size)
            ax = axes[r, c * 2 + j]
            ax.imshow(img, interpolation="nearest")
            geom = row.geometry if row.geometry.geom_type == "Polygon" else max(row.geometry.geoms, key=lambda g: g.area)
            xs, ys = np.array(geom.exterior.coords).T
            ax.plot((xs - xl) / C.RESOLUTION - 0.5, (yt - ys) / C.RESOLUTION - 0.5, color="yellow", lw=0.8)
            ax.set_title(f"#{i + 1} {year}" + (f"  {row.area_m2 / 1e4:.1f} ha" if j == 0 else ""), fontsize=8)
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / name, dpi=130)
    plt.close(fig)
    return True


# ------------------------------------------------------------------ metrics.json
FIGURE_FILES = {
    "shap_summary_built": "shap_summary_built.png", "shap_waterfall_correct": "shap_waterfall_correct.png",
    "shap_waterfall_wrong": "shap_waterfall_wrong.png", "pca": "pca.png", "tsne": "tsne.png", "nmf": "nmf.png",
    "ica": "ica.png", "clusters_tsne": "clusters_tsne.png", "importance": "importance_gain_vs_permutation.png",
    "confusion": "confusion_matrix.png", "class_maps": "class_maps.png", "change_map": "change_map.png",
    "patch_chips": "patch_chips.png", "roc_pr": "roc_pr.png", "validation_schemes": "validation_schemes.png",
    "model_comparison": "model_comparison.png", "tuning_comparison": "tuning_comparison.png",
    "transitions": "transitions.png", "logreg_l1_vs_l2": "logreg_l1_vs_l2.png",
    "association_rules": "association_rules.png",
}


def figure_paths():
    """Figures that exist, as paths relative to the outputs folder."""
    return {k: f"figures/{f}" for k, f in FIGURE_FILES.items() if (C.FIG_DIR / f).exists()}


def scaling_experiment(models):
    by_name = {m["name"]: m for m in models}
    pairs = [("RBF SVM", True, "RBF SVM (scaled)"), ("RBF SVM", False, "RBF SVM (raw features)"),
             ("XGBoost", True, "XGBoost (scaled features)"), ("XGBoost", False, "XGBoost (default)")]
    return [dict(model=m, scaled=s, cv_macro_f1_mean=by_name[n]["cv_macro_f1_mean"]) for m, s, n in pairs if n in by_name]


def scheme_rows(train):
    """validation_schemes for metrics.json and the figure.

    Leave-one-block-out shows the POOLED macro-F1 (all held-out predictions together). The mean over
    single blocks is misleading on a chart next to the others, because many blocks hold one or two classes
    only, so it is kept as extra fields.
    """
    rows = []
    for r in train["validation_schemes"] or []:
        row = {k: r[k] for k in ("scheme", "macro_f1_mean", "macro_f1_std")}
        if r["scheme"] == "Leave-one-block-out" and r.get("pooled_macro_f1") is not None:
            row.update(per_block_macro_f1_mean=r["macro_f1_mean"], per_block_macro_f1_std=r["macro_f1_std"],
                       macro_f1_mean=r["pooled_macro_f1"], macro_f1_std=0.0,
                       how="pooled macro-F1 over all held-out blocks (one block out at a time, 10,000-row subsample); "
                           "macro_f1_std is 0 because a pooled score has no spread; the per-block mean and std are in "
                           "per_block_macro_f1_mean / per_block_macro_f1_std")
        rows.append(row)
    return rows


def data_notes():
    """Short notes shown with the metrics: study area and why the baseline year is 2020."""
    return [
        "Study area: Lahore district plus a 2 km buffer, clipped at the Pakistan border (2,108 km\u00b2). Reference points were "
        "drawn in two regions, a central core (R- points) and the surrounding ring (G- points), each with its own strata; "
        "areas are estimated over both.",
        "The baseline year is 2020: spring 2019 imagery was too cloudy for a reliable composite.",
        "The 2024 season-A composite has no failed reads.",
    ]


def build_metrics(train, explain, transitions, areas, stratum_km2, sanity, n_patches, old, region_km2):
    keys = ["name", "cv_macro_f1_mean", "cv_macro_f1_std", "test_macro_f1", "test_overall_accuracy", "test_kappa",
            "test_log_loss", "cv_fold_scores", "fit_seconds", "mapable"]
    mc = train["mcnemar"]
    tuning = {m: [{k: r[k] for k in ("eval", "score", "best_so_far", "seconds", "params")} for r in rows]
              for m, rows in (train["tuning"] or {}).items()}
    timings = json.loads((C.WORK_DIR / "step_timings.json").read_text()) if (C.WORK_DIR / "step_timings.json").exists() else {}
    return {
        "demo": False,
        "baseline_year": B,
        "data_notes": data_notes(),
        "final_model": train["final_model"],
        "classes": CODES,
        "confusion_matrix": train["confusion_matrix"],
        "per_class": train["per_class"],
        "validation_schemes": scheme_rows(train),
        "models": [{k: r.get(k) for k in keys} for r in train["models"]],
        # --- extras, in the exact names the Django charts read
        "tuning": tuning,
        "feature_importance": explain["feature_importance_top15"] if explain else None,
        "roc": train["roc"],
        "pr": train["pr"],
        "class_area_km2": areas,
        "transitions_km2": [dict({"from": t["from_class"], "to": t["to_class"], "km2": t["km2_all"],
                                  "km2_confident": t["km2_confident"]}, **({"note": t["note"]} if t["note"] else {}))
                            for t in transitions],
        "svm_tuning": train["svm_tuning"],
        "scaling_experiment": scaling_experiment(train["models"]),
        "l1_l2": train["l1_l2"],
        "mcnemar": (dict(model_a=mc["first"], model_b=mc["second"], b=mc["only_first_correct"],
                         c=mc["only_second_correct"], p_value=mc["p_value"],
                         note=mc.get("note") or "Exact McNemar on locked-test pixels; neighbouring pixels are not independent, so p is optimistic.") if mc else None),
        "unsupervised": explain["unsupervised"] if explain else None,
        "sanity": sanity,
        **region_km2,
        # 07 and 08 results of an older study area do not describe this one: they must be rerun
        "association_rules": old.get("association_rules") if "aoi_km2" in old else None,
        "area_estimate": old.get("area_estimate") if "aoi_km2" in old else None,
        "figures": figure_paths(),
        "timings": timings,
        # --- more detail for the report
        "validation_scheme_details": train["validation_schemes"],
        "tuned_xgb_params": train["tuned_xgb_params"],
        "tuning_best": train["tuning_best"],
        "logreg_coefficients": train["logreg_coefficients"],
        "roc_auc": train["roc_auc"],
        "shap_top_built": explain["shap"]["mean_abs_shap_built"] if explain else None,
        "stratum_area_km2": stratum_km2,
        "n_change_patches": n_patches,
        "notes": [
            "Class areas and transition areas are pixel counts from the smoothed maps. The sample-based area estimate with "
            "95% confidence intervals (Olofsson et al. 2014) is in area_estimate, from 08_area_estimate.py.",
            "Confusion matrix, per-class scores and test macro-F1 are measured against ESA WorldCover 2021 labels on the locked "
            "test blocks, so they measure agreement with WorldCover, not truth.",
            "Models were trained on development blocks only; the locked test blocks were scored once per model.",
            "Change statistics use post-classification comparison; errors in both maps compound in the change map.",
            "Confident change = winning class probability >= 0.6 in both 2020 and 2024; the rest is 'uncertain change'.",
            "Cropland -> bare is listed as 'possible construction': cleared land often becomes built-up later.",
        ],
    }


# ------------------------------------------------------------------ figures
def draw_figures(train, maps, code, transitions):
    for y, m in maps.items():
        plots.class_map_figure(m[::4, ::4], y, f"class_map_{y}.png")
    plots.class_maps_figure({y: m[::4, ::4] for y, m in maps.items()})
    plots.change_map_figure(code[::4, ::4])
    plots.confusion_figure(train["confusion_matrix"])
    plots.schemes_figure(scheme_rows(train))
    plots.models_figure(train["models"])
    plots.tuning_figure(train["tuning"])
    plots.logreg_figure(train["logreg_coefficients"])
    plots.transitions_figure([r for r in transitions if r["from_class"] != r["to_class"]])
    proba = C.WORK_DIR / "final_test_proba.npz"
    if proba.exists():
        p = np.load(proba)
        plots.roc_pr_figure(p["y_test"], p["proba"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    metrics_path = C.OUT_DIR / "metrics.json"
    if metrics_path.exists() and not args.force:
        log("skip (metrics.json exists) - use --force to redo")
        return
    old = json.loads(metrics_path.read_text()) if metrics_path.exists() else {}      # keep 07/08 results on a re-run
    t0 = time.time()
    gb = C.geobox()
    for year in C.EPOCHS:
        if not C.on_grid(C.OUT_DIR / f"class_{year}.tif", gb):
            raise SystemExit(f"class_{year}.tif is not on the current grid: run 05_predict.py first.")
    aoi, core = C.aoi_mask(gb), C.core_mask(gb)
    ring = aoi & ~core
    region_km2 = {"aoi_km2": round(float(aoi.sum() * PIXEL_M2 / 1e6), 2), "core_km2": round(float(core.sum() * PIXEL_M2 / 1e6), 2),
                  "ring_km2": round(float(ring.sum() * PIXEL_M2 / 1e6), 2)}
    log("study area:", region_km2)
    train = json.loads((C.WORK_DIR / "train_results.json").read_text())
    explain_path = C.WORK_DIR / "explain_results.json"
    explain = json.loads(explain_path.read_text()) if explain_path.exists() else None

    log("smoothing class maps (3x3 majority, sieve 10 px)")
    raw21 = read_class(C.TRAIN_YEAR, aoi)
    maps = {y: smooth(raw21 if y == C.TRAIN_YEAR else read_class(y, aoi)) for y in C.EPOCHS}
    s0, s21, s1 = maps[B], maps[C.TRAIN_YEAR], maps[F]
    maxp0, maxp1 = read_max_prob(B), read_max_prob(F)
    del aoi

    code, confident, both = change_raster(s0, s1, maxp0, maxp1)
    C.write_cog(C.OUT_DIR / f"change_{B}_{F}.tif", code, gb, nodata=None)
    log(f"change raster: {int((code > 0).sum())} changed px ({int((code == UNCERTAIN).sum())} uncertain)")

    patches = build_patches(code, np.minimum(maxp0, maxp1), gb)
    per_t = patches.groupby(["from_class", "to_class"]).size().to_dict()
    log(f"{len(patches)} change patches >= 0.5 ha; per transition: {per_t}")
    if len(patches) > MAX_PATCHES_WARN:
        log(f"WARNING: {len(patches)} polygons is more than {MAX_PATCHES_WARN}; the web app may be slow (raise MIN_PATCH_M2?)")
    write_geojson(patches, C.OUT_DIR / "change_patches.geojson", ["from_class", "to_class", "mean_confidence", "area_m2"])

    transitions = transition_table(s0, s1, confident, both)
    write_csv(C.OUT_DIR / "transition_matrix.csv", transitions)
    for t in transitions:
        if t["note"] and t["km2_all"] > 0:
            log(f"{t['from_class']} -> {t['to_class']}: {t['km2_all']} km2, {t['note']}")
    areas = class_areas(maps)
    write_csv(C.OUT_DIR / "class_area.csv", [dict(year=y, **a) for y, a in areas.items()])

    sl = C.core_slices(gb)
    core_masks = strata(s0[sl], s1[sl], code[sl])                       # core strata, over the core window only
    ring_masks = {n: m & ring for n, m in strata(s0, s1, code).items()}   # ring strata, over AOI minus core
    stratum_km2 = stratum_areas(core_masks, ring_masks)
    pts = reference_points(s0, s1, ring_masks, gb)
    write_geojson(pts, C.OUT_DIR / "reference_points.geojson", ["sample_id", "stratum", f"map_class_{B}", f"map_class_{F}"])
    log(f"{len(pts)} reference points: {pts.stratum.value_counts().to_dict()}")
    del core_masks, ring_masks, core, ring

    blocks = validation_blocks(gb, train)
    write_geojson(blocks, C.OUT_DIR / "validation_blocks.geojson", ["block_id", "fold", "n_test", "accuracy", "macro_f1"])
    log(f"{len(blocks)} validation blocks")

    # --- sanity checks
    sel, largest = largest_crop_to_built(patches)
    if largest:
        write_csv(C.OUT_DIR / "largest_crop_to_built_patches.csv", largest)
    chips_ok = False
    try:
        chips_ok = patch_chips_figure(sel, gb)
    except Exception as exc:                      # a missing composite must not stop the whole step
        log("WARNING: patch chips not drawn:", exc)
    flips = flip_stats(s0, s21, s1)
    sanity = dict(worldcover_agreement_test=worldcover_agreement(raw21), flip_share=flips["flip_share"],
                  flip_details=flips, largest_patches=largest)
    log(f"sanity: WorldCover agreement on test blocks {sanity['worldcover_agreement_test']['accuracy']}, "
        f"flip share {sanity['flip_share']:.4f}, chips drawn: {chips_ok}")

    draw_figures(train, maps, code, transitions)
    C.record_timing("06_change_and_area", time.time() - t0)
    metrics = build_metrics(train, explain, transitions, areas, stratum_km2, sanity, len(patches), old, region_km2)
    metrics_path.write_text(json.dumps(C.json_safe(metrics), indent=1))
    log(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
