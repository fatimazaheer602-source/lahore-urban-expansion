"""Image chips for AI-assisted labelling of the reference points (local prototype run).

For every point: Esri World Imagery Wayback at zoom 18 (~0.5 m), a ~190 m window for 2020 and 2024 side by side,
the point's 10 m Sentinel-2 grid pixel outlined in yellow. The chips carry the point id only: no map class and no
stratum, so labelling stays blind. Also looks up the imagery capture date for each point and year.

    pipeline/.venv/bin/python tools/ai_labelling/make_chips.py [--new-only]

--new-only: process only points that have no manifest entry yet (a top-up); old chips and entries are not touched.
"""
import datetime
import io
import time
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data" / "work" / "labelling"
CHIPS = WORK / "chips"
TILE_CACHE = WORK / "tile_cache"
RELEASES = {  # Wayback release -> captured spring 2020 / Feb 2024 over Lahore (checked with the metadata service)
    2020: ("29260", "https://metadata.maptiles.arcgis.com/arcgis/rest/services/World_Imagery_Metadata_2020_r16/MapServer"),
    2024: ("16453", None),
}
TILE_URL = "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/{rel}/{z}/{y}/{x}"
Z, HALF = 18, 192          # zoom, half window in pixels (384 px ~ 190 m)
GRID_X0, GRID_Y1, RES = 419150, 3501960, 10  # the pipeline's UTM 43N 10 m grid (common.geobox)
to_utm = Transformer.from_crs(4326, 32643, always_xy=True)
to_ll = Transformer.from_crs(32643, 4326, always_xy=True)
UA = {"User-Agent": "lulc-prototype/0.1"}


def world_px(lon, lat):
    n = 256 * 2 ** Z
    x = (lon + 180) / 360 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


TILEMAP_URL = "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tilemap/{rel}/{z}/{y}/{x}"


def fetch(url):
    for attempt in range(4):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            if attempt == 3:
                raise
        except Exception:
            if attempt == 3:
                raise


def tile(rel, x, y):
    """A release only stores the tiles that changed in it; the tilemap service names the release that holds this tile
    as it looked at that release (falling back to the zoom-17 parent tile, upscaled, if zoom 18 has no imagery)."""
    f = TILE_CACHE / rel / f"{Z}_{x}_{y}.jpg"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        try:
            data = fetch(TILE_URL.format(rel=rel, z=Z, x=x, y=y))
        except urllib.error.HTTPError:
            tm = json.loads(fetch(TILEMAP_URL.format(rel=rel, z=Z, x=x, y=y)))
            try:
                data = fetch(TILE_URL.format(rel=tm["select"][0], z=Z, x=x, y=y)) if tm.get("data") == [1] else None
            except urllib.error.HTTPError:
                data = None
            if data is None:  # no zoom-18 tile in this release: upscale the zoom-17 parent quarter
                tm17 = json.loads(fetch(TILEMAP_URL.format(rel=rel, z=Z - 1, x=x // 2, y=y // 2)))
                parent = Image.open(io.BytesIO(fetch(TILE_URL.format(rel=tm17["select"][0], z=Z - 1, x=x // 2, y=y // 2)))).convert("RGB")
                q = parent.crop(((x % 2) * 128, (y % 2) * 128, (x % 2) * 128 + 128, (y % 2) * 128 + 128)).resize((256, 256), Image.BICUBIC)
                buf = io.BytesIO(); q.save(buf, "JPEG", quality=92); data = buf.getvalue()
                f.with_suffix(".z17").touch()  # marker: this tile is an upscaled zoom-17 parent
        f.write_bytes(data)
    return Image.open(f).convert("RGB")


def window(rel, lon, lat):
    cx, cy = world_px(lon, lat)
    x0, y0 = int(cx - HALF), int(cy - HALF)
    img = Image.new("RGB", (2 * HALF, 2 * HALF))
    for tx in range(x0 // 256, (x0 + 2 * HALF) // 256 + 1):
        for ty in range(y0 // 256, (y0 + 2 * HALF) // 256 + 1):
            img.paste(tile(rel, tx, ty), (tx * 256 - x0, ty * 256 - y0))
            if (TILE_CACHE / rel / f"{Z}_{tx}_{ty}.z17").exists():
                Z17.add((rel, round(lon, 6), round(lat, 6)))
    return img, x0, y0


def pixel_outline(lon, lat):
    e, n = to_utm.transform(lon, lat)
    col, row = math.floor((e - GRID_X0) / RES), math.floor((GRID_Y1 - n) / RES)
    ex0, ny1 = GRID_X0 + col * RES, GRID_Y1 - row * RES
    corners = [(ex0, ny1), (ex0 + RES, ny1), (ex0 + RES, ny1 - RES), (ex0, ny1 - RES)]
    return [world_px(*to_ll.transform(x, y)) for x, y in corners]


def capture_date(meta_url, lon, lat):
    q = dict(f="json", tolerance=0, returnGeometry="false", imageDisplay="512,512,96", layers="all", sr=4326,
             geometry=json.dumps({"x": lon, "y": lat, "spatialReference": {"wkid": 4326}}), geometryType="esriGeometryPoint",
             mapExtent=f"{lon - .01},{lat - .01},{lon + .01},{lat + .01}")
    try:
        r = json.load(urllib.request.urlopen(urllib.request.Request(meta_url + "/identify?" + urllib.parse.urlencode(q), headers=UA), timeout=60))
        a = r["results"][0]["attributes"]
        m, d, y = (int(v) for v in (a.get("SRC_DATE2") or a["SRC_DATE"]).split()[0].split("/"))
        return f"{y:04d}-{m:02d}-{d:02d}"
    except Exception:
        return None


WAYBACK_CFG = "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
_date_cache = {}
DATE_CACHE_FILE = WORK / "date_cache.json"
Z17 = set()  # (release, lon, lat) whose chip window contains an upscaled zoom-17 tile


def release_list():
    """Every Wayback release: [(release_date 'YYYY-MM-DD', release_id, metadataLayerUrl)] sorted by date."""
    cfg = json.loads(fetch(WAYBACK_CFG))
    out = []
    for rel, v in cfg.items():
        out.append((v["itemTitle"].rsplit(" ", 1)[-1].rstrip(")"), rel, v["metadataLayerUrl"]))
    return sorted(out)


def cached_date(meta_url, lon, lat):
    k = f"{meta_url}|{lon}|{lat}"
    if k not in _date_cache:
        d = capture_date(meta_url, lon, lat)
        if d is None:  # one retry: None can be a transient failure as well as "no coverage"
            time.sleep(1)
            d = capture_date(meta_url, lon, lat)
        _date_cache[k] = d
        if len(_date_cache) % 25 == 0:
            DATE_CACHE_FILE.write_text(json.dumps(_date_cache))
    return _date_cache[k]


def _days(d, ref):
    return abs((datetime.date.fromisoformat(d) - datetime.date.fromisoformat(ref)).days)


def score(year, d):
    """Lower is better. Tiers first, then distance to the year's ideal date."""
    if d is None:
        return (9, 0)
    if year == 2020:
        tier = 0 if "2020-01" <= d[:7] <= "2020-06" else 1 if d[:4] == "2020" else 2 if "2019-10" <= d[:7] <= "2020-12" else 3
        return (tier, _days(d, "2020-04-01"))
    tier = (0 if "2024-02" <= d[:7] <= "2024-10" else 1 if d[:4] == "2024" else
            2 if ("2023-07" <= d[:7] <= "2023-12" or "2025-01" <= d[:7] <= "2025-06") else 3)
    return (tier, _days(d, "2024-06-01"))


def on_target(year, d):
    return d is not None and d[:4] == str(year)


def candidates(year, rels):
    """Releases that can matter, oldest first. The capture date at a point never goes backwards from one release to the
    next (a release only adds/replaces imagery), so the date is a step function of the release and a binary search on it
    finds the two releases around the ideal date: ~6 metadata calls per point and year instead of ~30."""
    lo, hi = ("2019-01", "2022-06") if year == 2020 else ("2023-01", "2026-06")
    return [r for r in rels if lo <= r[0][:7] <= hi]


def choose(year, p, rels, cur_rel):
    """Binary-search the first release whose capture date is >= the ideal date (2020-04-01 / 2024-06-01); the best
    imagery is that release or the one just before it. A None (no/failed metadata) is treated as older than the ideal."""
    ideal = "2020-04-01" if year == 2020 else "2024-06-01"
    cs = candidates(year, rels)
    lo, hi = 0, len(cs)  # first index with date >= ideal lies in [lo, hi]
    seen = {}

    def get(i):
        if i not in seen:
            seen[i] = cached_date(cs[i][2], p["lon"], p["lat"])
        return seen[i]

    while lo < hi:
        mid = (lo + hi) // 2
        d = get(mid)
        if d is not None and d >= ideal:
            hi = mid
        else:
            lo = mid + 1
    picks = [i for i in (lo - 1, lo) if 0 <= i < len(cs)]
    for i in picks:
        get(i)
    ok = [i for i in picks if seen[i] is not None]
    if not ok:  # no metadata at all around the ideal: probe a few releases further out
        for i in (lo - 2, lo + 1, lo - 3, lo + 2):
            if 0 <= i < len(cs) and get(i) is not None:
                ok.append(i)
    if not ok:
        return cur_rel, None
    # equal capture dates in several releases: take the earliest release that already has it
    best = min(ok, key=lambda i: (score(year, seen[i]), i))
    return cs[best][1], seen[best]


def make(p, rels_sel):
    out = CHIPS / f"{p['id']}.png"
    font = ImageFont.load_default()
    canvas = Image.new("RGB", (4 * HALF + 12, 2 * HALF + 22), "white")
    for i, year in enumerate((2020, 2024)):
        rel = rels_sel[year]
        img, x0, y0 = window(rel, p["lon"], p["lat"])
        d = ImageDraw.Draw(img)
        d.polygon([(x - x0, y - y0) for x, y in pixel_outline(p["lon"], p["lat"])], outline=(255, 230, 0), width=2)
        canvas.paste(img, (i * (2 * HALF + 12), 22))
        ImageDraw.Draw(canvas).text((i * (2 * HALF + 12) + 4, 4), f"point {p['id']}  {year}  (~190 m wide, yellow = 10 m pixel)", fill="black", font=font)
    canvas.save(out)
    return p["id"]


def dist(ms, key):
    from collections import Counter
    c = Counter((m[key] or "None")[:7] if m[key] else "None" for m in ms)
    return dict(sorted(c.items()))


def main():
    import sys
    new_only = "--new-only" in sys.argv[1:]  # only points without a manifest entry; old entries/chips stay untouched
    CHIPS.mkdir(parents=True, exist_ok=True)
    pts = [p for p in json.loads((WORK / "points.json").read_text()) if p["zone"]]
    mf = WORK / "manifest.json"
    old = {m["id"]: m for m in json.loads(mf.read_text())} if mf.exists() else {}
    if new_only:
        pts = [p for p in pts if p["id"] not in old]
        print(f"--new-only: {len(pts)} points without a manifest entry")
    if DATE_CACHE_FILE.exists():
        _date_cache.update(json.loads(DATE_CACHE_FILE.read_text()))
    rels = release_list()
    meta_of = {r: m for _, r, m in rels}
    default = {2020: RELEASES[2020][0], 2024: RELEASES[2024][0]}
    cur = {}
    for p in pts:
        o = old.get(p["id"], {})
        cur[p["id"]] = dict(release_2020=o.get("release_2020", default[2020]), release_2024=o.get("release_2024", default[2024]),
                            date_2020=o.get("date_2020"), date_2024=o.get("date_2024"))
    before = [dict(cur[p["id"]]) for p in pts]

    def work(p):
        c = dict(cur[p["id"]])
        changed = False
        for y in (2020, 2024):
            if on_target(y, c[f"date_{y}"]):
                continue  # already in the target year: keep
            rel, d = choose(y, p, rels, c[f"release_{y}"])
            if score(y, d) < score(y, c[f"date_{y}"]):
                if rel != c[f"release_{y}"]:
                    changed = True
                c[f"release_{y}"], c[f"date_{y}"] = rel, d
        return p, c, changed

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(work, pts))
    DATE_CACHE_FILE.write_text(json.dumps(_date_cache))
    todo = [(p, c) for p, c, ch in res if ch or not (CHIPS / f"{p['id']}.png").exists()]
    print(f"{len(todo)} chips to (re)generate")
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda pc: make(pc[0], {2020: pc[1]["release_2020"], 2024: pc[1]["release_2024"]}), todo))
    manifest = [dict(id=p["id"], zone=p["zone"], chip=f"chips/{p['id']}.png", date_2020=c["date_2020"], date_2024=c["date_2024"],
                     release_2020=c["release_2020"], release_2024=c["release_2024"],
                     z17_2020=(c["release_2020"], round(p["lon"], 6), round(p["lat"], 6)) in Z17 or None,
                     z17_2024=(c["release_2024"], round(p["lon"], 6), round(p["lat"], 6)) in Z17 or None)
                for p, c, _ in res]
    if new_only:
        manifest = list(old.values()) + manifest  # old entries exactly as they were, new ones appended
    mf.write_text(json.dumps(manifest, indent=0))
    for y in (2020, 2024):
        print(y, "before:", dist(before, f"date_{y}"))
        print(y, "after: ", dist([c for _, c, _ in res], f"date_{y}"))
    for p, c, _ in res:
        for y in (2020, 2024):
            if not on_target(y, c[f"date_{y}"]):
                print(f"off-target {y}: id {p['id']} date {c[f'date_{y}']} release {c[f'release_{y}']}")


if __name__ == "__main__":
    main()
