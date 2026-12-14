"""Step 8: bias-corrected area estimates with 95% confidence intervals.

Counting map pixels gives a biased area because the map has errors. Olofsson et al. (2014) estimate the area
from the hand-labelled reference points, weighted by how big each sampling stratum is on the map:

    p_ij = W_i * n_ij / n_i.          W_i = mapped area share of stratum i, n_ij = points of stratum i with
                                      reference class j, n_i. = labelled points in stratum i
    area_j = A_total * sum_i p_ij
    S(p_.j) = sqrt( sum_i W_i^2 * (n_ij/n_i.) * (1 - n_ij/n_i.) / (n_i. - 1) )
    95% CI = 1.96 * A_total * S(p_.j)

The study area has two regions (06_change_and_area.py): the core (the central box, points R-0001...) and the
ring (the rest, points G-0001...). Each region has its own strata, ring ones prefixed "ring_", and each stratum's
weight is its mapped area over the whole study area. Two designs are estimated from the same points:
  map2024  strata = map2024_<class> + ring_map2024_<class>  -> area of each class, overall / user's / producer's
           accuracy (pooled over both regions; a stratum's map class is the class in its name)
  change   strata = crop->built, stable crop, stable built, other change, other stable (core + ring versions)
           -> area of each reference transition, headline "X +- Y km2 of cropland became built-up"
--region core uses the core strata only (area = the core box), e.g. before any ring point is labelled.

Input (one of):
  --points FILE        GeoJSON or CSV with columns stratum, final_class_2020, final_class_2024
  --api URL --token T  GET URL/api/v1/reference-points/?format=geojson&limit=5000 from the Django app
Strata areas come from metrics.json ("stratum_area_km2", written by 06_change_and_area.py).
Points of both regions go in one file (or one API call).
A design needs at least 2 labelled points in every one of its strata; otherwise it is skipped with a message.
Result goes into metrics.json ("area_estimate").

    python 08_area_estimate.py --points labelled_points.geojson
    python 08_area_estimate.py --api http://127.0.0.1:8000 --token <bearer token>
"""
from __future__ import annotations

import argparse
import csv
import json
import time

import numpy as np

import common as C

log = C.log
CODES = C.CLASS_CODES
Z95 = 1.96
MIN_PER_STRATUM = 2
CORE_DESIGNS = {
    "map2024": [f"map2024_{c}" for c in CODES],
    "change": ["change_crop_to_built", "stable_crop", "stable_built", "other_change", "stable_other"],
}
DESIGNS = {d: v + [f"ring_{s}" for s in v] for d, v in CORE_DESIGNS.items()}      # core + ring strata


def map_class(stratum: str) -> str:
    """The 2024 map class of a map2024 stratum, core or ring: map2024_built / ring_map2024_built -> built."""
    return stratum.removeprefix("ring_").removeprefix("map2024_")


# ------------------------------------------------------------------ reading points
def points_from_geojson(obj: dict) -> list[dict]:
    feats = obj.get("features") or (obj.get("results") or {}).get("features") or []
    return [dict(f.get("properties") or {}) for f in feats]


def read_points(path) -> list[dict]:
    text = open(path, encoding="utf-8").read()
    if str(path).lower().endswith(".csv"):
        return list(csv.DictReader(text.splitlines()))
    return points_from_geojson(json.loads(text))


def fetch_points(api_url: str, token: str) -> list[dict]:
    import requests
    url = api_url.rstrip("/") + "/api/v1/reference-points/?format=geojson&limit=5000"
    r = requests.get(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "lahore-lulc-pipeline"}, timeout=120)
    r.raise_for_status()
    return points_from_geojson(r.json())


def clean(v) -> str:
    v = (v or "").strip() if isinstance(v, str) else ""
    return v if v in CODES else ""


# ------------------------------------------------------------------ the estimator
def stratified_estimate(strata, refs, areas):
    """Olofsson area estimate for every reference class seen.

    strata, refs: one entry per labelled point. areas: {stratum: mapped km2}, the weights.
    Returns {"total_km2", "n_i", "classes": {class: dict(estimated_km2, ci95_km2, ...)}, plus the matrices for accuracy}.
    """
    names = [s for s in areas if s in set(strata)]
    A = float(sum(areas[s] for s in names))
    W = {s: areas[s] / A for s in names}
    classes = sorted(set(refs))
    strata, refs = np.array(strata), np.array(refs)
    n_i = {s: int((strata == s).sum()) for s in names}
    n_ij = {s: {j: int(((strata == s) & (refs == j)).sum()) for j in classes} for s in names}
    out = {}
    for j in classes:
        p = {s: n_ij[s][j] / n_i[s] for s in names}
        area = A * sum(W[s] * p[s] for s in names)
        var = sum(W[s] ** 2 * p[s] * (1 - p[s]) / (n_i[s] - 1) for s in names)
        out[j] = dict(estimated_km2=round(area, 4), ci95_km2=round(Z95 * A * np.sqrt(var), 4),
                      n_reference=int(sum(n_ij[s][j] for s in names)))
    return dict(total_km2=round(A, 4), n_i=n_i, classes=out, _W=W, _n_ij=n_ij, _names=names)


def ratio(strata, y, x, W):
    """Estimate R = sum W_h ybar_h / sum W_h xbar_h and its variance (Cochran's ratio estimator, stratified).

    strata, y, x: one entry per labelled point; y and x are 0/1 indicators. Needs >= 2 points per stratum.
    """
    num = den = 0.0
    parts = []
    for h, w in W.items():
        m = strata == h
        yh, xh = y[m].astype(float), x[m].astype(float)
        num += w * yh.mean()
        den += w * xh.mean()
        parts.append((w, len(yh), yh.var(ddof=1), xh.var(ddof=1), np.cov(yh, xh, ddof=1)[0, 1]))
    if den == 0:
        return None, None
    R = num / den
    var = sum(w ** 2 * (sy + R ** 2 * sx - 2 * R * sxy) / n for w, n, sy, sx, sxy in parts) / den ** 2
    return R, max(var, 0.0)


def accuracy_measures(strata, refs, W, stratum_class):
    """Overall, user's and producer's accuracy (Olofsson et al. 2014) when several strata can share a map class.

    Row of the error matrix = map class of the stratum (stratum_class), column = reference class.
    W: stratum -> weight. Core and ring strata with the same map class are pooled:
      p_ij = sum over strata h of class i of W_h n_hj / n_h
      overall = sum p_jj;  user's_j = p_jj / p_j.;  producer's_j = p_jj / p_.j
    With one stratum per class this is the formula of the paper (eqs. 1-7).
    """
    strata, refs = np.array(strata), np.array(refs)
    map_of = np.array([stratum_class[s] for s in strata])
    one = np.ones(len(strata), dtype=bool)
    hit = refs == map_of
    r, v = ratio(strata, hit, one, W)
    out = dict(overall_accuracy=dict(value=round(r, 4), ci95=round(Z95 * np.sqrt(v), 4)))
    users, producers = {}, {}
    for j in sorted(set(stratum_class[s] for s in W)):
        in_j = map_of == j
        r, v = ratio(strata, hit & in_j, in_j, W)       # x is constant within a stratum: the map-class marginal
        users[j] = dict(value=None, ci95=None) if r is None else dict(value=round(r, 4), ci95=round(Z95 * np.sqrt(v), 4))
        r, v = ratio(strata, hit & in_j, refs == j, W)
        producers[j] = dict(value=None, ci95=None) if r is None else dict(value=round(r, 4), ci95=round(Z95 * np.sqrt(v), 4))
    return dict(**out, users_accuracy=users, producers_accuracy=producers)


def check_design(points, design, wanted=None):
    """Labelled points of one design and a list of strata that have too few of them."""
    need_base = design == "change"
    wanted = set(wanted or DESIGNS[design])
    rows = []
    for p in points:
        if p.get("stratum") not in wanted:
            continue
        r24 = clean(p.get(f"final_class_{C.FINAL_YEAR}"))
        r0 = clean(p.get(f"final_class_{C.BASELINE_YEAR}"))
        if r24 and (r0 or not need_base):
            rows.append((p["stratum"], r0, r24))
    counts = {s: sum(1 for r in rows if r[0] == s) for s in sorted(wanted)}
    short = {s: n for s, n in counts.items() if n < MIN_PER_STRATUM}
    return rows, counts, short


def estimate_design(design, rows, stratum_km2, wanted=None):
    strata = [r[0] for r in rows]
    wanted = wanted or DESIGNS[design]
    areas = {s: stratum_km2[s] for s in wanted if s in stratum_km2}
    if design == "map2024":
        est = stratified_estimate(strata, [r[2] for r in rows], areas)
        acc = accuracy_measures(strata, [r[2] for r in rows], est["_W"], {s: map_class(s) for s in est["_names"]})
        classes = {}
        for c in CODES:
            e = est["classes"].get(c, dict(estimated_km2=0.0, ci95_km2=0.0, n_reference=0))
            mapped = round(sum(a for s, a in areas.items() if map_class(s) == c), 4)
            classes[c] = dict(mapped_km2=mapped, **e, users_accuracy=acc["users_accuracy"].get(c),
                              producers_accuracy=acc["producers_accuracy"].get(c))
        return dict(n_points=len(rows), total_km2=est["total_km2"], points_per_stratum=est["n_i"],
                    overall_accuracy=acc["overall_accuracy"], classes=classes)
    labels = [f"{r[1]}->{r[2]}" for r in rows]
    est = stratified_estimate(strata, labels, areas)
    cats = {k: dict(v) for k, v in est["classes"].items()}
    if "crop->built" in cats:
        cats["crop->built"]["mapped_km2"] = round(sum(a for s, a in areas.items() if s.removeprefix("ring_") == "change_crop_to_built"), 4)
    return dict(n_points=len(rows), total_km2=est["total_km2"], points_per_stratum=est["n_i"], categories=cats)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--points", help="GeoJSON or CSV with stratum, final_class_2020, final_class_2024")
    ap.add_argument("--api", help="base URL of the Django app, e.g. http://127.0.0.1:8000")
    ap.add_argument("--token", help="bearer token for --api")
    ap.add_argument("--region", choices=["all", "core"], default="all",
                    help="core: use only the core strata (area = the core box); all: core + ring (the study area)")
    ap.add_argument("--metrics", default=str(C.OUT_DIR / "metrics.json"))
    args = ap.parse_args()
    t0 = time.time()
    if bool(args.points) == bool(args.api):
        raise SystemExit("Give either --points FILE or --api URL --token TOKEN.")
    if args.api and not args.token:
        raise SystemExit("--api needs --token (get one from POST /api/v1/token/).")
    try:
        metrics = json.loads(open(args.metrics).read())
        stratum_km2 = metrics["stratum_area_km2"]
    except (OSError, KeyError, ValueError):
        raise SystemExit(f"{args.metrics} has no stratum_area_km2: run 06_change_and_area.py first.")

    points = read_points(args.points) if args.points else fetch_points(args.api, args.token)
    log(f"{len(points)} reference points read")
    result, messages = {}, []
    for design in DESIGNS:
        wanted = CORE_DESIGNS[design] if args.region == "core" else DESIGNS[design]
        rows, counts, short = check_design(points, design, wanted)
        log(f"{design}: labelled points per stratum {counts}")
        if short:
            messages.append(f"{design}: not enough labelled points (need >= {MIN_PER_STRATUM} per stratum), short: {short}")
            continue
        result[design] = estimate_design(design, rows, stratum_km2, wanted)
    for m in messages:
        log("SKIPPED", m)
    if not result:
        log("No area estimate written. Label more reference points (both years for the change design) and run again.")
        return
    est = dict(method="Olofsson et al. (2014) stratified estimator", confidence_level=0.95, region=args.region,
               skipped=messages, **result)
    # flat keys read by the web app: classes by code, transitions as "<from>_<to>", each {km2, ci95_km2}
    if "map2024" in result:
        est["classes"] = {c: dict(km2=v["estimated_km2"], ci95_km2=v["ci95_km2"])
                          for c, v in result["map2024"]["classes"].items()}
    if "change" in result:
        est["transitions"] = {k.replace("->", "_"): dict(km2=v["estimated_km2"], ci95_km2=v["ci95_km2"])
                              for k, v in result["change"]["categories"].items()}
    ch = result.get("change", {}).get("categories", {}).get("crop->built")
    if ch:
        est["headline"] = (f"{ch['estimated_km2']:.2f} +- {ch['ci95_km2']:.2f} km2 of cropland became built-up ({C.BASELINE_YEAR}-{C.FINAL_YEAR}); "
                           f"the map alone counts {ch.get('mapped_km2')} km2")
        log(est["headline"])
    C.update_metrics(area_estimate=est)
    C.record_timing("08_area_estimate", time.time() - t0)
    log("updated metrics.json (area_estimate)")


if __name__ == "__main__":
    main()
