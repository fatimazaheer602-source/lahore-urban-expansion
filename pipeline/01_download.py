"""Download every input.

  - Lahore district outline (from a Pakistan districts file, pcode PK617; kept in data/raw/)
  - geoBoundaries Pakistan ADM3 (tehsils) for the Explore dashboard
  - ESA WorldCover 2021, AOI window, reprojected onto the pipeline grid (nearest)
  - the study area polygon data/raw/aoi.geojson (Lahore district + 2 km, clipped at the border; common.build_aoi)
  - Sentinel-2 L2A Collection 1 cloud-masked seasonal median composites, 3 years x 2 seasons. The AOI spans
    four MGRS tiles; scenes of the same solar day are mosaicked into one date (odc.stac groupby="solar_day").

Memory-light by design: each band is loaded on its own as uint16 and the median is taken
in row strips, so peak RAM stays under about 2 GB. Restartable: finished files are skipped.

    python 01_download.py                 # everything
    python 01_download.py --only labels   # boundary, admin units, WorldCover only
    python 01_download.py --years 2021    # composites for one year
    python 01_download.py --dry-run       # only count the STAC scenes and tiles per year/season

Composites already on disk are kept only if they sit on the current grid. A composite on another grid
makes the script stop: move it out of data/raw/composites/ first.
"""
from __future__ import annotations

import argparse
import json
import os
import time

os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "5")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "3")
# Abort only stalled transfers (< 10 KB/s for 60 s); a total-time cap cut off slow but healthy band reads.
os.environ.setdefault("GDAL_HTTP_LOW_SPEED_TIME", "60")
os.environ.setdefault("GDAL_HTTP_LOW_SPEED_LIMIT", "10000")
os.environ.setdefault("GDAL_HTTP_CONNECTTIMEOUT", "20")
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.tiff")

import numpy as np
import rasterio
import rasterio.shutil
from rasterio.enums import Resampling
from rasterio.warp import reproject, transform_bounds
from scipy import ndimage

import common as C

LABS_DISTRICTS = C.RAW_DIR / "districts.geojson"   # only needed if lahore_district.geojson is missing


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def write_cog(path, data, gb, nodata=None, descriptions=None, dtype=None):
    """Write (bands, h, w) or (h, w) as a deflate COG on the pipeline grid (GDAL 3.4 readable)."""
    data = data if data.ndim == 3 else data[None]
    tmp = path.with_suffix(".tmp.tif")
    profile = dict(driver="GTiff", width=gb.width, height=gb.height, count=data.shape[0],
                   dtype=dtype or data.dtype, crs=C.CRS, transform=gb.affine, nodata=nodata,
                   tiled=True, blockxsize=512, blockysize=512, compress="DEFLATE",
                   predictor=3 if np.dtype(dtype or data.dtype).kind == "f" else 2)
    with rasterio.open(tmp, "w", **profile) as dst:
        dst.write(data.astype(profile["dtype"]))
        if descriptions:
            for i, d in enumerate(descriptions, 1):
                dst.set_band_description(i, d)
    rasterio.shutil.copy(tmp, path, driver="COG", compress="DEFLATE",
                         predictor="YES" if profile["predictor"] else "NO", overview_resampling="nearest")
    tmp.unlink()


# ------------------------------------------------------------------ vectors
def district_outline():
    target = C.RAW_DIR / "lahore_district.geojson"
    if target.exists():
        return
    d = json.loads(LABS_DISTRICTS.read_text())
    lahore = [f for f in d["features"] if f["properties"].get("pcode") == "PK617"]
    d["features"] = lahore
    target.write_text(json.dumps(d))
    log("saved", target, f"({len(lahore)} feature)")


def admin_units():
    target = C.RAW_DIR / "pak_adm3.geojson"
    if target.exists():
        return
    import requests
    try:
        meta = requests.get("https://www.geoboundaries.org/api/current/gbOpen/PAK/ADM3/", timeout=60).json()
        url = meta.get("simplifiedGeometryGeoJSON") or meta["gjDownloadURL"]
        r = requests.get(url, timeout=300)
        r.raise_for_status()
        target.write_bytes(r.content)
        log("saved", target, f"{len(r.content) / 1e6:.1f} MB")
    except Exception as exc:  # optional input: the Explore page falls back to the demo grid
        log("WARNING: geoBoundaries ADM3 download failed:", exc)


# ------------------------------------------------------------------ WorldCover labels
def worldcover():
    target = C.RAW_DIR / "worldcover_2021_grid.tif"
    gb = C.geobox()
    if target.exists():
        if C.on_grid(target, gb):
            return
        C.STALE_DIR.mkdir(parents=True, exist_ok=True)       # file on another grid: keep it aside, never reuse it
        aside = C.STALE_DIR / target.name
        target.rename(aside)
        log(f"{target.name} is on another grid: moved to {aside}")
    t0 = time.time()
    with rasterio.open(C.WORLDCOVER_URL) as src:
        w, s, e, n = transform_bounds(C.CRS, src.crs, *gb.boundingbox, densify_pts=21)
        pad = 0.01
        win = src.window(w - pad, s - pad, e + pad, n + pad).round_offsets().round_lengths()
        codes = src.read(1, window=win)
        src_transform = src.window_transform(win)
        src_crs = src.crs
    grid = np.zeros((gb.height, gb.width), dtype="uint8")
    reproject(codes, grid, src_transform=src_transform, src_crs=src_crs,
              dst_transform=gb.affine, dst_crs=C.CRS, resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
    write_cog(target, grid, gb, nodata=0, descriptions=["worldcover_2021_code"])
    vals, counts = np.unique(grid, return_counts=True)
    log(f"saved {target} in {time.time() - t0:.0f}s; codes:", dict(zip(vals.tolist(), counts.tolist())))


# ------------------------------------------------------------------ Sentinel-2 composites
def search_scenes(catalog, year: int, season: str, max_cloud: float, end: str | None = None):
    """STAC items over the AOI bounds (several MGRS tiles), in a fixed order (date, id)."""
    start, default_end = C.SEASONS[season]
    end = end or default_end
    for attempt in range(1, 6):                      # the STAC API occasionally stalls: time out and retry
        try:
            items = catalog.search(
                collections=[C.STAC_COLLECTION], bbox=C.aoi_lonlat_bounds(), datetime=f"{year}-{start}/{year}-{end}",
                query={"eo:cloud_cover": {"lt": max_cloud}},
            ).item_collection()
            return sorted(items, key=lambda i: (i.datetime, i.id))
        except Exception as exc:
            log(f"  search attempt {attempt} failed: {exc!r}")
            if attempt == 5:
                raise
            time.sleep(10 * attempt)


def composite(year: int, season: str, catalog, pool: int, max_cloud: float = C.MAX_CLOUD, min_clear: int = C.MIN_CLEAR, end: str | None = None,
              dry_run: bool = False):
    import odc.stac

    target = C.composite_path(year, season)
    gb = C.geobox()
    if target.exists() and not dry_run:
        if not C.on_grid(target, gb):
            raise SystemExit(f"{target} is not on the current pipeline grid. Move it out of data/raw/composites first.")
        log("skip (exists)", target.name)
        return
    start, default_end = C.SEASONS[season]
    end = end or default_end
    items = search_scenes(catalog, year, season, max_cloud, end)
    tiles = sorted({i.properties.get("grid:code", i.id.split("_")[1]) for i in items})
    log(f"{year} {season}: {len(items)} scenes on tiles {tiles}")
    if dry_run:
        return
    if len(items) == 0:
        raise SystemExit(f"No scenes for {year} {season}; widen the season.")
    t0 = time.time()
    # fail_on_error=True: a failed read must not silently drop a date from one band only (that would make
    # the epochs differ). Each band load is retried; if it still fails the script stops with an error.
    common = dict(geobox=gb, groupby="solar_day", pool=pool, fail_on_error=True, progress=None)

    def load(band, resampling):
        for attempt in range(1, 5):
            try:
                return odc.stac.load(items, bands=[band], resampling=resampling, **common)[band]
            except Exception as exc:
                log(f"  {band}: load attempt {attempt} failed: {exc!r}"[:300])
                if attempt == 4:
                    raise
                time.sleep(30 * attempt)

    scl = load("scl", "nearest")
    times = scl.time.values
    bad = np.empty(scl.shape, dtype=bool)
    for t in range(scl.shape[0]):
        bad[t] = ndimage.binary_dilation(np.isin(scl.values[t], C.BAD_SCL), iterations=3)
    del scl
    log(f"  SCL mask: {len(times)} dates, {time.time() - t0:.0f}s")

    out = np.full((len(C.BANDS), gb.height, gb.width), np.nan, dtype="float32")
    n_clear = None
    strip = 256
    for bi, band in enumerate(C.BANDS):
        tb = time.time()
        da = load(band, "bilinear")
        if not np.array_equal(da.time.values, times):
            raise RuntimeError(f"{band}: dates differ from SCL dates")
        dn = da.values  # (T, H, W) uint16, 0 = nodata
        del da
        if band == "red":
            n_clear = ((dn != 0) & ~bad).sum(axis=0).astype("uint8")
        for r0 in range(0, gb.height, strip):
            s = dn[:, r0:r0 + strip].astype("float32")
            s[(s == 0) | bad[:, r0:r0 + strip]] = np.nan
            s = np.clip(s * 1e-4 - 0.1, 0, 1)          # Collection 1 scale and offset
            with np.errstate(all="ignore"):
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", RuntimeWarning)
                    out[bi, r0:r0 + strip] = np.nanmedian(s, axis=0)
        del dn
        log(f"  {band:9s} {time.time() - tb:5.0f}s")

    thin = n_clear < min_clear
    out[:, thin] = np.nan
    write_cog(target, out, gb, nodata=np.nan, descriptions=C.BANDS)
    write_cog(C.COMPOSITE_DIR / f"clear_count_{year}_{season}.tif", n_clear, gb, nodata=None)
    report = {"year": year, "season": season, "window": f"{start}/{end}", "max_scene_cloud": max_cloud, "min_clear": min_clear, "scenes": len(items), "dates": len(times),
              "thin_share": round(float(thin.mean()), 4), "minutes": round((time.time() - t0) / 60, 1)}
    (C.COMPOSITE_DIR / f"s2_{year}_{season}.json").write_text(json.dumps(report, indent=2))
    log(f"  saved {target.name}: {report}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["labels", "composites"], default=None)
    ap.add_argument("--years", type=int, nargs="*", default=[C.TRAIN_YEAR, C.BASELINE_YEAR, C.FINAL_YEAR])  # 2021 first: training needs it
    ap.add_argument("--pool", type=int, default=4, help="parallel HTTP reads")
    ap.add_argument("--seasons", nargs="*", default=list(C.SEASONS), help="subset of seasons, e.g. A")
    ap.add_argument("--max-cloud", type=float, default=C.MAX_CLOUD,
                    help="scene-level cloud limit; raise it for a season with too few clear dates: "
                         "the per-pixel SCL mask still removes the clouds")
    ap.add_argument("--end", default=None, help="override the season end date MM-DD (widen by 2-3 weeks)")
    ap.add_argument("--min-clear", type=int, default=C.MIN_CLEAR,
                    help="minimum clear observations per pixel (default 3). Lower it only for a season with very few clear\n"
                         "dates, where widening the season would catch the wheat harvest and create false change")
    ap.add_argument("--dry-run", action="store_true", help="only search STAC and print scene counts and tiles")
    args = ap.parse_args()

    if args.dry_run:
        args.only = "composites"
    if args.only in (None, "labels"):
        district_outline()
        admin_units()
        worldcover()
    if args.only in (None, "composites"):
        import odc.stac
        from pystac_client import Client
        odc.stac.configure_rio(cloud_defaults=True)
        catalog = Client.open(C.STAC_URL, timeout=(20, 120))
        for year in args.years:
            for season in args.seasons:
                composite(year, season, catalog, args.pool, args.max_cloud, args.min_clear, args.end, args.dry_run)
    log("done")


if __name__ == "__main__":
    main()
