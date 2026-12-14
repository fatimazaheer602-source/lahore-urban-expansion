"""Step 7: association rules on 1 km grid cells.

Question: which place characteristics go together with new built-up land? Each 1 km cell becomes a
"basket" of yes/no items, and Apriori finds item combinations that occur together more often than chance.

Items (all per 1 km cell):
  has_new_built          >= 2% of the cell's pixels changed to built-up with confidence (2020 -> 2024)
  near_main_road         the cell is within 500 m of an OSM motorway / trunk / primary / secondary road
  cropland_share_2020    more than 50% of the cell was cropland in 2020
  near_river             the cell is within 1 km of an OSM waterway=river
  near_existing_built    the 8 neighbouring cells held >= 10% built-up land in 2020 (the cell itself is
                         left out, so the item does not repeat what the cell contains)

Rule measures: support = share of cells with all the items; confidence = share of cells with the antecedent
that also have the consequent; lift = confidence / support of the consequent (lift > 1: they co-occur
more than if independent). The Apriori code below is a small own implementation (no extra packages).

OSM data comes from the Overpass API for the bounds of the study area (data/raw/aoi.geojson) and is cached in
data/raw/osm_roads.geojson and osm_rivers.geojson, each with an osm_<name>.bbox.json that records the bounds
it was downloaded for. A cache without a matching bounds file (e.g. from other bounds) is moved to
data/work/stale_inputs/ and downloaded again. Cells outside the study area have no mapped pixels and are dropped.
Needs 05 and 06 (class_2020.tif and change_2020_2024.tif). Result goes into metrics.json ("association_rules").

    python 07_association_rules.py [--force] [--min-support 0.05]
"""
from __future__ import annotations

import argparse
import itertools
import json
import time

import geopandas as gpd
import numpy as np
import rasterio
from scipy import ndimage
from shapely.geometry import LineString, box

import common as C

C.limit_threads()
log = C.log

CELL_PX = 100                          # 1 km at 10 m
ROAD_BUFFER_M = 500
RIVER_BUFFER_M = 1000
NEW_BUILT_MIN_SHARE = 0.02
CROP_SHARE_MIN = 0.50
EXISTING_BUILT_MIN_SHARE = 0.10
ITEMS = ["has_new_built", "near_main_road", f"cropland_share_{C.BASELINE_YEAR}", "near_river", "near_existing_built"]

OVERPASS_URLS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
USER_AGENT = "lahore-lulc-pipeline"
ROADS_QUERY = '[out:json][timeout:180];way["highway"~"^(motorway|trunk|primary|secondary)$"]({s},{w},{n},{e});out geom;'
RIVERS_QUERY = '[out:json][timeout:180];way["waterway"="river"]({s},{w},{n},{e});out geom;'


# ------------------------------------------------------------------ OSM download (cached)
def overpass(query: str) -> dict:
    """POST one Overpass query; try the next server if one fails. Tests replace this function."""
    import requests
    last = None
    for url in OVERPASS_URLS:
        try:
            r = requests.post(url, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=240)
            r.raise_for_status()
            return r.json()
        except Exception as exc:                 # network trouble: try the next server
            last = exc
            log(f"  Overpass {url} failed: {exc}")
    raise SystemExit(f"Overpass download failed on every server ({last}). Try again later.")


def overpass_to_geojson(data: dict) -> dict:
    """Overpass 'out geom' JSON -> GeoJSON LineStrings (ways only)."""
    feats = []
    for el in data.get("elements", []):
        pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
        if el.get("type") == "way" and len(pts) >= 2:
            feats.append({"type": "Feature", "properties": {"osm_id": el["id"], **el.get("tags", {})},
                          "geometry": {"type": "LineString", "coordinates": pts}})
    return {"type": "FeatureCollection", "features": feats}


def load_osm(name: str, query: str, force: bool) -> gpd.GeoDataFrame:
    path = C.RAW_DIR / f"osm_{name}.geojson"
    meta = C.RAW_DIR / f"osm_{name}.bbox.json"
    bounds = [round(v, 4) for v in C.aoi_lonlat_bounds()]
    fresh = path.exists() and meta.exists() and json.loads(meta.read_text()) == bounds
    if force or not fresh:
        if path.exists():                       # stale cache (other bounds): keep it aside, never reuse it
            C.STALE_DIR.mkdir(parents=True, exist_ok=True)
            aside, k = C.STALE_DIR / path.name, 1
            while aside.exists():
                aside, k = C.STALE_DIR / f"{path.stem}.{k}{path.suffix}", k + 1
            path.rename(aside)
            log(f"moved old {path.name} to {aside}")
        w, s, e, n = bounds
        log(f"downloading OSM {name} from Overpass")
        path.write_text(json.dumps(overpass_to_geojson(overpass(query.format(s=s, w=w, n=n, e=e)))))
        meta.write_text(json.dumps(bounds))
    gdf = gpd.read_file(path) if path.stat().st_size > 60 else gpd.GeoDataFrame(geometry=[], crs=4326)
    log(f"OSM {name}: {len(gdf)} ways")
    return gdf.set_crs(4326, allow_override=True).to_crs(C.CRS) if len(gdf) else gdf


# ------------------------------------------------------------------ 1 km cells and their items
def block_sum(mask: np.ndarray) -> np.ndarray:
    """Sum a 2-D array over 100 x 100 pixel cells (edge cells are smaller)."""
    rows = np.arange(0, mask.shape[0], CELL_PX)
    cols = np.arange(0, mask.shape[1], CELL_PX)
    return np.add.reduceat(np.add.reduceat(mask.astype("int32"), rows, axis=0), cols, axis=1)


def near_cells(lines: gpd.GeoDataFrame, buffer_m: float, cell_geoms) -> np.ndarray:
    if len(lines) == 0:
        log("WARNING: no OSM lines, so this item is False everywhere")
        return np.zeros(len(cell_geoms), dtype=bool)
    zone = lines.geometry.buffer(buffer_m).union_all()
    return np.array([g.intersects(zone) for g in cell_geoms])


def ring_share(share: np.ndarray) -> np.ndarray:
    """Mean of the 8 neighbouring cells' values (edge cells use the neighbours they have)."""
    kernel = np.ones((3, 3))
    total = ndimage.convolve(share, kernel, mode="constant")
    count = ndimage.convolve(np.ones_like(share), kernel, mode="constant")
    return (total - share) / np.maximum(count - 1, 1)


def build_cells(class19, change, gb, roads, rivers):
    """Return (boolean table cells x ITEMS, cell geometries, n cells). Cells with under half their pixels mapped are dropped."""
    valid = block_sum(class19 > 0)
    size = block_sum(np.ones(class19.shape, dtype=bool))
    ok = valid >= 0.5 * size
    new_built = (change > 0) & (change < 255) & (change % 10 == 1) & (change // 10 != 1)
    share = lambda m: block_sum(m) / np.maximum(valid, 1)  # noqa: E731
    built19, crop19 = share(class19 == 1), share(class19 == 2)
    nrow, ncol = valid.shape
    geoms = [box(gb.affine.c + c * CELL_PX * C.RESOLUTION, gb.affine.f - (r + 1) * CELL_PX * C.RESOLUTION,
                 gb.affine.c + (c + 1) * CELL_PX * C.RESOLUTION, gb.affine.f - r * CELL_PX * C.RESOLUTION)
             for r in range(nrow) for c in range(ncol)]
    table = np.column_stack([
        (share(new_built) >= NEW_BUILT_MIN_SHARE).ravel(),
        near_cells(roads, ROAD_BUFFER_M, geoms),
        (crop19 > CROP_SHARE_MIN).ravel(),
        near_cells(rivers, RIVER_BUFFER_M, geoms),
        (ring_share(built19) >= EXISTING_BUILT_MIN_SHARE).ravel(),
    ])
    keep = ok.ravel()
    return table[keep], [g for g, k in zip(geoms, keep) if k]


# ------------------------------------------------------------------ Apriori (own implementation)
def apriori(table: np.ndarray, min_support: float) -> dict:
    """Frequent itemsets {frozenset(item indices): support}, built level by level.

    Level k candidates are unions of two frequent (k-1)-itemsets; a candidate is kept only if all its
    (k-1)-subsets are frequent (the Apriori property) and its own support reaches min_support.
    """
    n = len(table)
    freq = {}
    level = []
    for i in range(table.shape[1]):
        sup = table[:, i].mean()
        if sup >= min_support:
            freq[frozenset([i])] = float(sup)
            level.append(frozenset([i]))
    k = 2
    while level:
        candidates = {a | b for a, b in itertools.combinations(level, 2) if len(a | b) == k}
        level = []
        for cand in candidates:
            if not all(frozenset(sub) in freq for sub in itertools.combinations(cand, k - 1)):
                continue
            sup = table[:, sorted(cand)].all(axis=1).sum() / n
            if sup >= min_support:
                freq[cand] = float(sup)
                level.append(cand)
        k += 1
    return freq


def make_rules(freq: dict, names: list[str], min_confidence: float) -> list[dict]:
    """Every split of every frequent itemset into antecedent -> consequent, with support, confidence and lift."""
    rules = []
    for itemset, sup in freq.items():
        if len(itemset) < 2:
            continue
        for r in range(1, len(itemset)):
            for ante in itertools.combinations(sorted(itemset), r):
                ante = frozenset(ante)
                cons = itemset - ante
                conf = sup / freq[ante]
                if conf < min_confidence:
                    continue
                rules.append(dict(antecedent=[names[i] for i in sorted(ante)], consequent=[names[i] for i in sorted(cons)],
                                  support=round(sup, 4), confidence=round(conf, 4), lift=round(conf / freq[cons], 4)))
    return sorted(rules, key=lambda r: (-r["lift"], -r["confidence"], -r["support"]))


def rules_figure(rules):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    top = rules[:10][::-1]
    if not top:
        return False
    fig, ax = plt.subplots(figsize=(10, 4.5))
    ax.barh([" + ".join(r["antecedent"]) + "  =>  " + " + ".join(r["consequent"]) for r in top],
            [r["lift"] for r in top], color="#257de0")
    ax.axvline(1, color="#999", ls="--")
    ax.set_xlabel("Lift (1 = no association)")
    ax.set_title("Association rules between 1 km cell characteristics: top 10 by lift")
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "association_rules.png", dpi=150)
    plt.close(fig)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--force", action="store_true", help="download the OSM data again and redo the rules")
    ap.add_argument("--min-support", type=float, default=0.05)
    ap.add_argument("--min-confidence", type=float, default=0.3)
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()
    t0 = time.time()
    gb = C.geobox()
    roads = load_osm("roads", ROADS_QUERY, args.force)
    rivers = load_osm("rivers", RIVERS_QUERY, args.force)
    with rasterio.open(C.OUT_DIR / f"class_{C.BASELINE_YEAR}.tif") as a, rasterio.open(C.OUT_DIR / f"change_{C.BASELINE_YEAR}_{C.FINAL_YEAR}.tif") as b:
        class19, change = a.read(1), b.read(1)
    table, _ = build_cells(class19, change, gb, roads, rivers)
    log(f"{len(table)} cells; item support: " + ", ".join(f"{n} {table[:, i].mean():.2f}" for i, n in enumerate(ITEMS)))

    freq = apriori(table, args.min_support)
    rules = make_rules(freq, ITEMS, args.min_confidence)
    log(f"{len(freq)} frequent itemsets, {len(rules)} rules (support >= {args.min_support}, confidence >= {args.min_confidence})")
    for r in rules[:args.top]:
        log(f"  {r['antecedent']} => {r['consequent']}  support {r['support']:.3f} confidence {r['confidence']:.3f} lift {r['lift']:.2f}")

    summary = dict(n_cells=int(len(table)), min_support=args.min_support, min_confidence=args.min_confidence,
                   item_support={n: round(float(table[:, i].mean()), 4) for i, n in enumerate(ITEMS)},
                   definitions={"cell": "1 km x 1 km",
                                "has_new_built": f">= {NEW_BUILT_MIN_SHARE:.0%} of pixels became built-up (confident)",
                                "near_main_road": f"within {ROAD_BUFFER_M} m of motorway/trunk/primary/secondary",
                                ITEMS[2]: f"cropland > {CROP_SHARE_MIN:.0%} of the cell in {C.BASELINE_YEAR}",
                                "near_river": f"within {RIVER_BUFFER_M} m of waterway=river",
                                "near_existing_built": f"neighbouring cells >= {EXISTING_BUILT_MIN_SHARE:.0%} built-up in {C.BASELINE_YEAR}"})
    figs = {}
    metrics_path = C.OUT_DIR / "metrics.json"
    if rules_figure(rules) and metrics_path.exists():
        figs = json.loads(metrics_path.read_text()).get("figures", {})
        figs["association_rules"] = "figures/association_rules.png"
    extra = dict(figures=figs) if figs else {}
    C.update_metrics(association_rules=rules[:args.top], association_summary=summary, **extra)
    C.record_timing("07_association_rules", time.time() - t0)
    log("updated metrics.json")


if __name__ == "__main__":
    main()
