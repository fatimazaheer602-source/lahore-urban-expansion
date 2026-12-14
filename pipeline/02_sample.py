"""Step 2: training labels and the spatial sample.

What this script does
  1. Remaps the WorldCover 2021 codes to our 5 classes.
  2. Removes boundary pixels: a pixel is kept only if its whole 3x3 neighbourhood has the same class
     (a per-class binary erosion), because mixed pixels carry the most label error.
  3. Removes pixels with missing 2021 composite values.
  4. Draws a stratified random sample of up to 20,000 pixels per class and computes the 32 features
     for those pixels only (never for the whole image, which would not fit in memory).
  5. Gives every pixel a 2 x 2 km block id, locks away 20% of the blocks as the final test set, and
     splits the remaining blocks into 5 folds with StratifiedGroupKFold.

Output: data/work/sample_2021.npz and data/work/sample_2021.json

    python 02_sample.py            # skip if the output exists
    python 02_sample.py --force
"""
from __future__ import annotations

import argparse
import json
import time

import numpy as np
import rasterio
from scipy import ndimage
from sklearn.model_selection import StratifiedGroupKFold

import common as C

C.limit_threads()
log = C.log

OUT_NPZ = C.WORK_DIR / "sample_2021.npz"
OUT_JSON = C.WORK_DIR / "sample_2021.json"
PER_CLASS = 20_000
TEST_SHARE = 0.20


def clean_label_map(codes: np.ndarray) -> np.ndarray:
    """WorldCover codes -> 5-class map (0 = dropped), keeping only pixels whose 3x3 neighbourhood is one class."""
    classes = C.remap_worldcover(codes)
    clean = np.zeros_like(classes)
    window = np.ones((3, 3), dtype=bool)
    for k in range(1, len(C.CLASS_CODES) + 1):
        # border_value=0: pixels on the image edge have no full neighbourhood and are dropped
        clean[ndimage.binary_erosion(classes == k, structure=window, border_value=0)] = k
    return clean


def complete_pixels(path_a, path_b) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Read both 2021 composites; return them and a mask of pixels with all 20 bands present."""
    with rasterio.open(path_a) as a, rasterio.open(path_b) as b:
        season_a, season_b = a.read(), b.read()
    ok = np.ones(season_a.shape[1:], dtype=bool)
    for band_a, band_b in zip(season_a, season_b):          # one band at a time keeps temporaries small
        ok &= np.isfinite(band_a) & np.isfinite(band_b)
    return season_a, season_b, ok


def stratified_pixels(clean: np.ndarray, ok: np.ndarray, per_class: int, rng) -> tuple[np.ndarray, np.ndarray]:
    """Return (rows, cols) of up to `per_class` random candidate pixels for every class."""
    rows, cols, counts = [], [], {}
    for k, code in enumerate(C.CLASS_CODES, start=1):
        r, c = np.nonzero((clean == k) & ok)
        counts[code] = int(len(r))
        take = rng.choice(len(r), size=min(per_class, len(r)), replace=False) if len(r) else np.array([], int)
        rows.append(r[take])
        cols.append(c[take])
    log("candidate pixels per class (clean labels, complete features):", counts)
    return np.concatenate(rows), np.concatenate(cols)


def choose_test_blocks(block, y, rng_seed):
    """Lock away 20% of the blocks that contain samples.

    Seed 42 is tried first. A rare class such as water can sit in only a few blocks, so if the
    draw leaves a class with under 10% or over 35% of its pixels in the test set, the next seed is
    tried (at most 50 times). The seed actually used is stored in the summary.
    """
    blocks = np.unique(block)
    n_test = max(1, int(round(TEST_SHARE * len(blocks))))
    totals = np.bincount(y, minlength=6)
    for seed in range(rng_seed, rng_seed + 50):
        picked = np.random.default_rng(seed).permutation(blocks)[:n_test]
        share = np.bincount(y[np.isin(block, picked)], minlength=6)[1:] / np.maximum(totals[1:], 1)
        if share.min() >= 0.10 and share.max() <= 0.35:
            return picked, seed
    log("WARNING: no seed gave a balanced test split; using seed", rng_seed)
    return np.random.default_rng(rng_seed).permutation(blocks)[:n_test], rng_seed


def assign_folds(block, y, is_test):
    """Fold 0 = locked test; dev rows get fold 1..5 from StratifiedGroupKFold(5, shuffle, seed 42)."""
    fold = np.zeros(len(y), dtype="uint8")
    dev = np.flatnonzero(~is_test)
    cv = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=C.SEED)
    for k, (_, val) in enumerate(cv.split(dev, y[dev], groups=block[dev]), start=1):
        fold[dev[val]] = k
    return fold


def build_sample(codes, season_a, season_b, ok, rng):
    clean = clean_label_map(codes)
    rows, cols = stratified_pixels(clean, ok, PER_CLASS, rng)
    X = C.features(season_a[:, rows, cols], season_b[:, rows, cols]).T          # (n, 32)
    y = clean[rows, cols].astype("uint8")
    keep = np.isfinite(X).all(axis=1)       # an index can still be NaN when its denominator is 0
    log(f"dropped {int((~keep).sum())} rows with a NaN index; {int(keep.sum())} rows kept")
    X, y, rows, cols = X[keep], y[keep], rows[keep], cols[keep]
    block = ((rows // C.BLOCK_PX) * 100 + cols // C.BLOCK_PX).astype("int32")
    test_blocks, seed_used = choose_test_blocks(block, y, C.SEED)
    is_test = np.isin(block, test_blocks)
    fold = assign_folds(block, y, is_test)
    return dict(X=X.astype("float32"), y=y, row=rows.astype("int32"), col=cols.astype("int32"),
                block=block, is_test=is_test, fold=fold), seed_used


def summarise(s, seed_used):
    classes = {}
    for k, code in enumerate(C.CLASS_CODES, start=1):
        m = s["y"] == k
        classes[code] = dict(total=int(m.sum()), test=int((m & s["is_test"]).sum()),
                             per_fold={int(f): int((m & (s["fold"] == f)).sum()) for f in range(1, 6)})
        # XGBoost needs every class in every training fold; warn early if one is missing
        for f in range(1, 6):
            train = (~s["is_test"]) & (s["fold"] != f) & m
            if not train.any():
                log(f"WARNING: class {code} has no training rows when fold {f} is held out")
    return dict(n_rows=int(len(s["y"])), n_blocks=int(len(np.unique(s["block"]))),
                n_test_blocks=int(len(np.unique(s["block"][s["is_test"]]))),
                n_dev_blocks=int(len(np.unique(s["block"][~s["is_test"]]))),
                test_split_seed=int(seed_used), classes=classes, feature_names=C.FEATURE_NAMES)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true", help="rebuild even if the output exists")
    args = ap.parse_args()
    if OUT_NPZ.exists() and not args.force:
        log("skip (exists)", OUT_NPZ, "- use --force to rebuild")
        return
    t0 = time.time()
    with rasterio.open(C.RAW_DIR / "worldcover_2021_grid.tif") as src:
        codes = src.read(1)
    log("reading 2021 composites (about 900 MB)")
    season_a, season_b, ok = complete_pixels(C.composite_path(2021, "A"), C.composite_path(2021, "B"))
    log(f"complete-feature share of the grid: {ok.mean():.3f}")
    sample, seed_used = build_sample(codes, season_a, season_b, ok, np.random.default_rng(C.SEED))
    del season_a, season_b
    np.savez_compressed(OUT_NPZ, **sample)
    summary = summarise(sample, seed_used)
    OUT_JSON.write_text(json.dumps(summary, indent=2))
    C.record_timing("02_sample", time.time() - t0)
    log(f"saved {OUT_NPZ.name}: {summary['n_rows']} rows, {summary['n_blocks']} blocks "
        f"({summary['n_test_blocks']} locked test), {time.time() - t0:.0f}s")
    for code, d in summary["classes"].items():
        log(f"  {code:6s} total {d['total']:6d}  test {d['test']:6d}  folds {list(d['per_fold'].values())}")


if __name__ == "__main__":
    main()
