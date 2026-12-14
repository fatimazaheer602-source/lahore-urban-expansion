"""Shared configuration for the Lahore LULC pipeline.

Every script imports its paths, the study-area grid, the class scheme and the
feature definition from here, so all epochs are processed identically.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

# BLAS/OpenMP read these variables when numpy loads, so set them before the numpy import below.
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_var, os.environ.get("LULC_THREADS", "6"))

import numpy as np

# ------------------------------------------------------------------ paths
PIPELINE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PIPELINE_DIR.parent                     # repository root
DATA_DIR = PROJECT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
COMPOSITE_DIR = RAW_DIR / "composites"
WORK_DIR = DATA_DIR / "work"                          # samples, models, intermediate rasters
OUT_DIR = DATA_DIR / "outputs"                        # what the web app reads (RESULTS_DIR)
FIG_DIR = OUT_DIR / "figures"
for _d in (RAW_DIR, COMPOSITE_DIR, WORK_DIR, OUT_DIR, FIG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ------------------------------------------------------------------ study area and grid
CORE_BBOX = (74.15, 31.35, 74.50, 31.65)              # lon/lat: the central core box. The model, the
                                                      # 550 R- reference points and the "core" strata belong to it.
AOI_PATH = RAW_DIR / "aoi.geojson"                    # study area: Lahore district + 2 km, clipped at the border
AOI_BUFFER_M = 2000
STALE_DIR = WORK_DIR / "stale_inputs"                  # inputs on another grid or bounds are moved here
CRS = "EPSG:32643"                                    # UTM 43N, working projection
RESOLUTION = 10                                        # metres
BLOCK_PX = 200                                         # 2 km spatial-CV blocks (200 px x 10 m)
SEED = 42

BASELINE_YEAR = 2020       # change is measured from here (2019 spring imagery was too cloudy for a reliable composite)
FINAL_YEAR = 2024
TRAIN_YEAR = 2021          # WorldCover labels exist for 2021, so the model is trained on 2021
EPOCHS = (BASELINE_YEAR, TRAIN_YEAR, FINAL_YEAR)
SEASONS = {"A": ("02-15", "04-15"), "B": ("09-15", "10-31")}

STAC_URL = "https://earth-search.aws.element84.com/v1"
STAC_COLLECTION = "sentinel-2-c1-l2a"
BANDS = ["blue", "green", "red", "rededge1", "rededge2", "rededge3", "nir", "nir08", "swir16", "swir22"]
BAD_SCL = [0, 1, 3, 8, 9, 10]                         # no data, saturated, shadow, cloud med/high, cirrus
MAX_CLOUD = 40
MIN_CLEAR = 3

WORLDCOVER_URL = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
                  "ESA_WorldCover_10m_2021_v200_N30E072_Map.tif")

# ------------------------------------------------------------------ classes
# Raster value = index + 1; probability band = index + 1 (matches geodata/api.py CLASS_ORDER).
CLASS_CODES = ["built", "crop", "veg", "bare", "water"]
CLASS_NAMES = ["Built-up", "Cropland", "Vegetation", "Bare", "Water"]
CLASS_COLORS = ["#fa0000", "#f096ff", "#006400", "#b4b4b4", "#0064c8"]
WORLDCOVER_TO_CLASS = {50: 1, 40: 2, 10: 3, 20: 3, 30: 3, 60: 4, 80: 5}   # other codes -> 0 (dropped)


def remap_worldcover(codes: np.ndarray) -> np.ndarray:
    out = np.zeros(codes.shape, dtype="uint8")
    for wc, cls in WORLDCOVER_TO_CLASS.items():
        out[codes == wc] = cls
    return out


def composite_path(year: int, season: str) -> Path:
    return COMPOSITE_DIR / f"s2_{year}_{season}.tif"


def core_geobox():
    """The original 10 m UTM 43N grid (built from CORE_BBOX). Its origin fixes the pixel lattice of every later grid."""
    from odc.geo.geobox import GeoBox
    from pyproj import Transformer

    t = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
    xs, ys = zip(*(t.transform(x, y) for x in CORE_BBOX[0::2] for y in CORE_BBOX[1::2]))
    snap = lambda v, f: f(v / RESOLUTION) * RESOLUTION  # noqa: E731
    bounds = (snap(min(xs), np.floor), snap(min(ys), np.floor), snap(max(xs), np.ceil), snap(max(ys), np.ceil))
    return GeoBox.from_bbox(bounds, crs=CRS, resolution=RESOLUTION)


def build_aoi(force: bool = False) -> Path:
    """Write data/raw/aoi.geojson once: (district + 2 km) clipped to Pakistan land, plus the whole core box.

    The core box is added because its north-west corner lies outside district + 2 km (about 87 km2); those
    pixels are already predicted and carry reference points, so they stay in the study area.
    """
    if AOI_PATH.exists() and not force:
        return AOI_PATH
    import json
    import geopandas as gpd
    from shapely.geometry import box, mapping

    district = gpd.read_file(RAW_DIR / "lahore_district.geojson").to_crs(CRS).union_all()
    tehsils = gpd.read_file(RAW_DIR / "pak_adm3.geojson").to_crs(CRS)
    near = tehsils[tehsils.intersects(district.buffer(5000))]
    land = near.geometry.union_all()
    cb = core_geobox().boundingbox
    aoi = district.buffer(AOI_BUFFER_M).intersection(land).union(box(cb.left, cb.bottom, cb.right, cb.top))
    ll = gpd.GeoSeries([aoi], crs=CRS).to_crs(4326).iloc[0]
    feature = {"type": "Feature", "geometry": mapping(ll),
               "properties": {"name": "Lahore study area", "km2": round(aoi.area / 1e6, 1),
                              "note": "district + 2 km buffer clipped to Pakistan land, plus the original core box"}}
    AOI_PATH.write_text(json.dumps({"type": "FeatureCollection", "features": [feature]}))
    return AOI_PATH


@lru_cache(maxsize=4)
def aoi_polygon(crs=CRS):
    """The study-area polygon in `crs` (default UTM 43N), built on first use."""
    import geopandas as gpd

    return gpd.read_file(build_aoi()).to_crs(crs).geometry.iloc[0]


def aoi_lonlat_bounds():
    """(west, south, east, north) of the study area, for STAC and OSM searches."""
    return tuple(float(v) for v in aoi_polygon(4326).bounds)


def geobox():
    """The one 10 m UTM 43N grid every raster uses: covers the study area, same lattice as the core grid.

    Pixel (row, col) of the old grid is pixel (row + core_offset[0], col + core_offset[1]) here, so every
    old pixel maps exactly to a new pixel.
    """
    from odc.geo.geobox import GeoBox

    cx0, cy1 = core_geobox().affine.c, core_geobox().affine.f
    minx, miny, maxx, maxy = aoi_polygon().bounds
    lattice = lambda v, origin, f: origin + f((v - origin) / RESOLUTION) * RESOLUTION  # noqa: E731
    bounds = (lattice(minx, cx0, np.floor), lattice(miny, cy1, np.floor), lattice(maxx, cx0, np.ceil), lattice(maxy, cy1, np.ceil))
    return GeoBox.from_bbox(bounds, crs=CRS, resolution=RESOLUTION)


def core_window(gb=None):
    """(row_off, col_off, height, width) of the old core grid inside `gb` (default: the new grid)."""
    gb = gb or geobox()
    core = core_geobox()
    col, row = (core.affine.c - gb.affine.c) / RESOLUTION, (gb.affine.f - core.affine.f) / RESOLUTION
    if col != int(col) or row != int(row) or col < 0 or row < 0:
        raise ValueError(f"core grid is not on the pixel lattice of the grid (offsets {row}, {col})")
    h, w = core.shape
    if row + h > gb.height or col + w > gb.width:
        raise ValueError("core grid does not fit inside the grid")
    return int(row), int(col), int(h), int(w)


def core_slices(gb=None):
    r, c, h, w = core_window(gb)
    return slice(r, r + h), slice(c, c + w)


def core_mask(gb):
    """True inside the old geobox's exact pixel extent."""
    m = np.zeros(gb.shape, dtype=bool)
    m[core_slices(gb)] = True
    return m


def aoi_mask(gb):
    """True inside the study area (pixel centres); the core window is always included."""
    from rasterio import features as rfeatures

    m = rfeatures.rasterize([(aoi_polygon(), 1)], out_shape=gb.shape, transform=gb.affine, fill=0, dtype="uint8").astype(bool)
    m[core_slices(gb)] = True
    return m


def on_grid(path, gb) -> bool:
    """Does the raster at `path` have exactly the grid `gb` (size and origin)? Used to refuse stale old-grid files."""
    import rasterio

    with rasterio.open(path) as src:
        a, b = src.transform, gb.affine
        return (src.width, src.height) == (gb.width, gb.height) and abs(a.c - b.c) < 1e-6 and abs(a.f - b.f) < 1e-6


def limit_threads(n: int | None = None) -> int:
    """Cap BLAS/OpenMP threads: RAM is tight on this laptop, so heavy steps run with fewer threads."""
    n = n or int(os.environ.get("LULC_THREADS", "6"))
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(var, str(n))
    return n


# ------------------------------------------------------------------ features
INDEX_NAMES = ["ndvi", "ndwi", "mndwi", "ndbi", "bsi"]
FEATURE_NAMES = (
    [f"{b}_A" for b in BANDS] + [f"{b}_B" for b in BANDS]
    + [f"{i}_A" for i in INDEX_NAMES] + [f"{i}_B" for i in INDEX_NAMES]
    + ["ndvi_diff_AB", "ndvi_max"]
)
N_FEATURES = len(FEATURE_NAMES)  # 32


def _nd(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        out = (a - b) / (a + b)
    out[~np.isfinite(out)] = np.nan
    return out


def indices(season: np.ndarray) -> np.ndarray:
    """season: (10, ...) reflectance in BANDS order -> (5, ...) NDVI, NDWI, MNDWI, NDBI, BSI."""
    b = dict(zip(BANDS, season))
    return np.stack([
        _nd(b["nir"], b["red"]),                                   # NDVI
        _nd(b["green"], b["nir"]),                                 # NDWI (McFeeters)
        _nd(b["green"], b["swir16"]),                              # MNDWI
        _nd(b["swir16"], b["nir"]),                                # NDBI
        _nd(b["swir16"] + b["red"], b["nir"] + b["blue"]),         # BSI
    ]).astype("float32")


def features(season_a: np.ndarray, season_b: np.ndarray) -> np.ndarray:
    """(10, ...) + (10, ...) reflectance -> (32, ...) float32 features in FEATURE_NAMES order.

    Works on image windows (10, h, w) and on sampled pixels (10, n). Missing stays NaN.
    """
    ia, ib = indices(season_a), indices(season_b)
    with np.errstate(invalid="ignore"):
        ndvi_max = np.fmax(ia[0], ib[0])
    return np.concatenate([
        season_a.astype("float32"), season_b.astype("float32"), ia, ib,
        (ia[0] - ib[0])[None], ndvi_max[None],
    ]).astype("float32")


# ------------------------------------------------------------------ helpers shared by scripts 02-06
def log(*a):
    import time
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def class_index_to_code(i: int) -> str:
    return CLASS_CODES[i]


def write_cog(path, data, gb, nodata=None, descriptions=None, dtype=None):
    """Write an array as a deflate COG on the pipeline grid (reuses the helper in 01_download.py)."""
    import importlib
    importlib.import_module("01_download").write_cog(path, data, gb, nodata=nodata,
                                                     descriptions=descriptions, dtype=dtype)


def convert_to_cog(tmp_path, path):
    """Turn a tiled GeoTIFF written window by window into a deflate COG (GDAL 3.4 readable), then delete it."""
    import rasterio.shutil
    rasterio.shutil.copy(tmp_path, path, driver="COG", compress="DEFLATE", predictor="YES",
                         overview_resampling="nearest")
    os.remove(tmp_path)


def threads() -> int:
    return int(os.environ.get("LULC_THREADS", "6"))


def json_safe(obj):
    """Replace NaN/inf with None (recursively) so the file is valid JSON for browsers."""
    if isinstance(obj, float):
        return obj if np.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


# ------------------------------------------------------------------ timings and metrics.json merging
def record_timing(step: str, seconds: float):
    """Merge one step's wall time into data/work/step_timings.json (06 copies it into metrics.json)."""
    import json
    path = WORK_DIR / "step_timings.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    data[step] = round(float(seconds), 1)
    path.write_text(json.dumps(data, indent=1))


def update_metrics(**keys):
    """Add or replace top-level keys of outputs/metrics.json without dropping the others (used by 07 and 08)."""
    import json
    path = OUT_DIR / "metrics.json"
    data = json.loads(path.read_text()) if path.exists() else {"demo": False}
    data.update(keys)
    timing_path = WORK_DIR / "step_timings.json"
    if timing_path.exists():                      # keep the per-step timings up to date
        data["timings"] = json.loads(timing_path.read_text())
    path.write_text(json.dumps(json_safe(data), indent=1))
