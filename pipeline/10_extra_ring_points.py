"""Top up one sampling stratum with extra simple-random reference points (default: ring_stable_crop, +70).

Why: the Olofsson estimator of 08_area_estimate.py weights every stratum by its mapped area W_i and divides by its
sample size n_i. ring_stable_crop (mapped crop in 2020 and 2024, outer ring) has W_i = 622.5 km2 but only 30 points,
so one omission point moves the area estimate by about 21 km2. This script draws more points in that same stratum.

What it does NOT change: the stratum definition and its mapped area (the mask is rebuilt with 06_change_and_area.py's
own functions on the same smoothed maps), the other strata, the existing points, the rasters and metrics.json. The
extra points are a further simple random sample of the same stratum, so n_i becomes 30 + 70 = 100 and the estimator
needs no other change.

The pixels are drawn from the stratum mask minus every pixel that already holds a reference point (G- from
reference_points.geojson, R- from the core-point export). Every drawn pixel is checked to be crop/crop (smoothed
maps) and inside the ring (AOI minus core) before anything is written. Pixel -> lon/lat is the same as
reference_points() of 06 (pixel centre, EPSG:32643 -> 4326, 6 decimals).

Writes data/outputs/reference_points_extra_<stratum>.geojson and appends the same features to
data/outputs/reference_points.geojson (backup first: reference_points.before_<stratum>_topup.geojson).

    python 10_extra_ring_points.py [--stratum ring_stable_crop] [--n 70] [--start-id 331] [--seed 52] [--dry-run]

The R- (core) points live only in the database; data/work/core_reference_points.json is their lon/lat export.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import Transformer
from shapely.geometry import Point

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

_spec = importlib.util.spec_from_file_location("change06", Path(__file__).resolve().parent / "06_change_and_area.py")
M6 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M6)          # module only defines functions; main() is guarded
log = C.log

COLUMNS = ["sample_id", "stratum", "map_class_2020", "map_class_2024"]


def build_maps():
    """The same smoothed 2020/2024 maps and ring as 06's main()."""
    gb = C.geobox()
    aoi, core = C.aoi_mask(gb), C.core_mask(gb)
    ring = aoi & ~core
    s = {y: M6.smooth(M6.read_class(y, aoi)) for y in (M6.B, M6.F)}
    return gb, aoi, core, ring, s[M6.B], s[M6.F]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stratum", default="ring_stable_crop")
    ap.add_argument("--n", type=int, default=70)
    ap.add_argument("--start-id", type=int, default=331)
    ap.add_argument("--seed", type=int, default=C.SEED + 10)
    ap.add_argument("--core-points", default=str(C.WORK_DIR / "core_reference_points.json"))
    ap.add_argument("--dry-run", action="store_true", help="draw and check, write nothing")
    args = ap.parse_args()
    if not args.stratum.startswith("ring_"):
        raise SystemExit("only ring strata are supported (the core R- points are not drawn here)")
    base = args.stratum[len("ring_"):]
    main_path = C.OUT_DIR / "reference_points.geojson"
    extra_path = C.OUT_DIR / f"reference_points_extra_{args.stratum}.geojson"
    if extra_path.exists():
        raise SystemExit(f"{extra_path} exists already: refusing to draw twice")

    gb, aoi, core, ring, s0, s1 = build_maps()
    mask = (M6.strata(s0, s1, np.zeros(s0.shape, "uint8"))[base]) & ring
    log(f"{args.stratum}: {int(mask.sum())} px = {mask.sum() * M6.PIXEL_M2 / 1e6:.4f} km2")

    to_utm = Transformer.from_crs(4326, C.CRS, always_xy=True)
    def pixel_of(lon, lat):
        x, y = to_utm.transform(lon, lat)
        c, r = ~gb.affine * (x, y)
        return int(np.floor(r)), int(np.floor(c))

    feats = json.loads(main_path.read_text())["features"]
    existing = {}                                   # flat pixel index -> sample_id
    for f in feats:
        r, c = pixel_of(*f["geometry"]["coordinates"])
        existing[r * s0.shape[1] + c] = f["properties"]["sample_id"]
    for p in json.loads(Path(args.core_points).read_text()):
        r, c = pixel_of(p["lon"], p["lat"])
        existing[r * s0.shape[1] + c] = p["sample_id"]
    log(f"{len(existing)} existing points occupy {len(set(existing))} pixels ({len(feats)} G- features)")

    # sanity: the rebuilt mask must contain every existing point of this stratum (proves the same maps as 06)
    old_in = [f for f in feats if f["properties"]["stratum"] == args.stratum]
    bad = [f["properties"]["sample_id"] for f in old_in
           if not mask.reshape(-1)[(lambda rc: rc[0] * s0.shape[1] + rc[1])(pixel_of(*f["geometry"]["coordinates"]))]]
    if bad:
        raise SystemExit(f"the rebuilt {args.stratum} mask does not contain existing points {bad}: maps differ from 06's, stop")
    log(f"existing {args.stratum} points: {len(old_in)}, all inside the rebuilt mask")

    rng = np.random.default_rng(args.seed)
    flat = M6.draw_points(mask, args.n, rng, set(existing))
    if len(flat) != args.n:
        raise SystemExit(f"drew {len(flat)} points, wanted {args.n}")
    assert len(set(flat.tolist())) == args.n and not (set(flat.tolist()) & set(existing)), "overlap with an existing pixel"
    r, c = np.divmod(flat, s0.shape[1])
    # the check before writing: crop/crop, inside the ring (AOI and not core), in the stratum mask
    assert (s0[r, c] == 2).all() and (s1[r, c] == 2).all(), "a drawn pixel is not crop/crop"
    assert ring[r, c].all() and aoi[r, c].all() and not core[r, c].any(), "a drawn pixel is outside the ring"
    assert mask[r, c].all()
    xs, ys = gb.affine * (c + 0.5, r + 0.5)
    rows = [dict(sample_id=f"G-{args.start_id + i:04d}", stratum=args.stratum, map_class_2020=M6.code_text(s0[r[i], c[i]]),
                 map_class_2024=M6.code_text(s1[r[i], c[i]]), geometry=Point(xs[i], ys[i])) for i in range(args.n)]
    ids = {f["properties"]["sample_id"] for f in feats}
    if ids & {x["sample_id"] for x in rows}:
        raise SystemExit("a new sample_id already exists")
    gdf = gpd.GeoDataFrame(rows, geometry="geometry", crs=C.CRS)
    log(f"drew {args.n} points, ids {rows[0]['sample_id']} .. {rows[-1]['sample_id']}; all checks passed")
    if args.dry_run:
        return

    M6.write_geojson(gdf, extra_path, COLUMNS)
    new = json.loads(extra_path.read_text())["features"]
    # round trip: the written coordinates must fall back on the drawn pixels
    for f, rr, cc in zip(new, r, c):
        assert pixel_of(*f["geometry"]["coordinates"]) == (int(rr), int(cc)), f["properties"]["sample_id"]
    backup = C.OUT_DIR / f"reference_points.before_{args.stratum}_topup.geojson"
    if backup.exists():
        raise SystemExit(f"{backup} exists already: refusing to overwrite")
    shutil.copy2(main_path, backup)
    # append as text so the 330 existing lines stay byte-identical
    lines = [ln.rstrip(",") for ln in extra_path.read_text().splitlines() if ln.startswith('{ "type": "Feature"')]
    assert len(lines) == args.n
    txt = main_path.read_text()
    head, tail = txt.rstrip().rsplit("\n]", 1)
    main_path.write_text(head + ",\n" + ",\n".join(lines) + "\n]" + tail + "\n")
    chk = json.loads(main_path.read_text())["features"]
    assert chk[:len(feats)] == feats and chk[len(feats):] == new and len(chk) == len(feats) + args.n
    log(f"wrote {extra_path.name}; {main_path.name} now has {len(chk)} features (backup {backup.name})")


if __name__ == "__main__":
    main()
