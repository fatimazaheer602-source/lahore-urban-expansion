"""Step 5: predict the whole study area for 2020, 2021 and 2024.

For every year the two seasonal composites are read in 1024 x 1024 windows, turned into the 32 features
and classified with the final model, so memory stays bounded (about 1 GB plus the model).

Outputs in data/outputs/ (all deflate COGs on the pipeline grid):
  class_{2020,2021,2024}.tif   uint8, 1 built, 2 crop, 3 veg, 4 bare, 5 water, 0 = no data
  prob_{2020,2024}.tif         5 bands uint8, probability x 100, band order built, crop, veg, bare, water
  entropy_2024.tif             uint8, prediction entropy / ln(5) x 100 (0 = certain, 100 = uniform)

A pixel is "no data" (class 0, probabilities 0, entropy 0) when all 20 band values are NaN or when it lies
outside the study area (common.aoi_mask: Lahore district + 2 km, clipped at the border, plus the core box).
Windows that fall wholly outside the study area are skipped, so nothing is predicted there.
Pixels with some bands missing are still predicted: XGBoost routes NaN itself and the other
models carry a median imputer inside their pipeline.

    python 05_predict.py                  # all three years
    python 05_predict.py --years 2024     # one year
    python 05_predict.py --force
"""
from __future__ import annotations

import argparse
import json
import time

import joblib
import numpy as np
import rasterio
from rasterio.windows import Window

import common as C

C.limit_threads()
log = C.log
WINDOW = 1024
N_CLASSES = len(C.CLASS_CODES)
PROB_YEARS = (C.BASELINE_YEAR, C.FINAL_YEAR)
ENTROPY_YEARS = (C.FINAL_YEAR,)


def window_list(height, width, size=None):
    size = size or WINDOW
    return [Window(c, r, min(size, width - c), min(size, height - r))
            for r in range(0, height, size) for c in range(0, width, size)]


def predict_window(model, a, b, inside=None):
    """a, b: (10, h, w) seasonal reflectance. Returns class (h,w) uint8, prob (5,h,w) uint8, entropy (h,w) uint8.

    inside: optional bool (h, w); pixels outside it stay 0 (no data).
    """
    h, w = a.shape[1:]
    valid = ~(np.isnan(a).all(axis=0) & np.isnan(b).all(axis=0))
    if inside is not None:
        valid &= inside
    cls = np.zeros((h, w), dtype="uint8")
    prob = np.zeros((N_CLASSES, h, w), dtype="uint8")
    ent = np.zeros((h, w), dtype="uint8")
    if not valid.any():
        return cls, prob, ent
    X = C.features(a[:, valid], b[:, valid]).T                        # (n_valid, 32); features() accepts (10, n)
    proba = model.predict_proba(np.ascontiguousarray(X)).astype("float32")
    del X
    cls[valid] = proba.argmax(axis=1).astype("uint8") + 1
    for k in range(N_CLASSES):
        prob[k][valid] = np.rint(proba[:, k] * 100).astype("uint8")
    entropy = -(proba * np.log(proba + 1e-9)).sum(axis=1) / np.log(N_CLASSES)
    ent[valid] = np.rint(np.clip(entropy, 0, 1) * 100).astype("uint8")
    return cls, prob, ent


def tmp_profile(gb, count):
    return dict(driver="GTiff", width=gb.width, height=gb.height, count=count, dtype="uint8", crs=C.CRS,
                transform=gb.affine, tiled=True, blockxsize=512, blockysize=512, compress="DEFLATE", predictor=2,
                BIGTIFF="IF_SAFER")


def outputs_for(year):
    out = {"class": C.OUT_DIR / f"class_{year}.tif"}
    if year in PROB_YEARS:
        out["prob"] = C.OUT_DIR / f"prob_{year}.tif"
    if year in ENTROPY_YEARS:
        out["entropy"] = C.OUT_DIR / f"entropy_{year}.tif"
    return out


def predict_year(model, year, gb, aoi):
    targets = outputs_for(year)
    tmps = {k: p.with_suffix(".tmp.tif") for k, p in targets.items()}
    counts = {"class": 1, "prob": N_CLASSES, "entropy": 1}
    t0 = time.time()
    wins = window_list(gb.height, gb.width)
    dsts = {k: rasterio.open(tmps[k], "w", **tmp_profile(gb, counts[k])) for k in targets}
    try:
        with rasterio.open(C.composite_path(year, "A")) as sa, rasterio.open(C.composite_path(year, "B")) as sb:
            for i, win in enumerate(wins, start=1):
                inside = aoi[win.row_off:win.row_off + win.height, win.col_off:win.col_off + win.width]
                if not inside.any():                       # all zeros = no data; unwritten blocks of the GeoTIFF read as 0
                    continue
                a, b = sa.read(window=win), sb.read(window=win)
                cls, prob, ent = predict_window(model, a, b, inside)
                dsts["class"].write(cls, 1, window=win)
                if "prob" in dsts:
                    dsts["prob"].write(prob, window=win)
                if "entropy" in dsts:
                    dsts["entropy"].write(ent, 1, window=win)
                if i % 10 == 0 or i == len(wins):
                    log(f"  {year}: window {i}/{len(wins)}  ({time.time() - t0:.0f}s)")
    finally:
        for d in dsts.values():
            d.close()
    for k, tmp in tmps.items():
        # class rasters declare 0 as nodata; probability and entropy rasters have no nodata value
        if k == "class":
            with rasterio.open(tmp, "r+") as ds:
                ds.nodata = 0
        C.convert_to_cog(tmp, targets[k])
    log(f"{year}: done in {(time.time() - t0) / 60:.1f} min -> {[p.name for p in targets.values()]}")
    return time.time() - t0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--years", type=int, nargs="*", default=list(C.EPOCHS))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    model = None
    gb = C.geobox()
    aoi = C.aoi_mask(gb)
    log(f"grid {gb.width} x {gb.height} px, {aoi.sum() * C.RESOLUTION ** 2 / 1e6:.0f} km2 inside the study area")
    timings = {}
    for year in args.years:
        for path in list(outputs_for(year).values()) + [C.composite_path(year, "A"), C.composite_path(year, "B")]:
            if path.exists() and not C.on_grid(path, gb):
                raise SystemExit(f"{path} is not on the current pipeline grid: move it aside first "
                                 "(outputs to data/work/stale_inputs/, composites out of data/raw/composites/).")
        if all(p.exists() for p in outputs_for(year).values()) and not args.force:
            log(f"skip {year} (outputs exist) - use --force to redo")
            continue
        if model is None:
            model = joblib.load(C.WORK_DIR / "final_model.joblib")
            log("loaded", type(model).__name__)
        timings[year] = predict_year(model, year, gb, aoi)
    log("epoch timings (s):", {y: round(t) for y, t in timings.items()})
    if timings:                                    # kept for metrics.json (06_change_and_area.py)
        path = C.WORK_DIR / "predict_timings.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        old.update({str(y): round(t) for y, t in timings.items()})
        path.write_text(json.dumps(old))
        C.record_timing("05_predict", sum(old.values()))


if __name__ == "__main__":
    main()
