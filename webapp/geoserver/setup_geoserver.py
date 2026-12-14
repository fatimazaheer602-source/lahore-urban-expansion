"""Publish the project's layers in GeoServer through its REST API.

Run after `docker compose up` and after the Django migrations and data load:
    python geoserver/setup_geoserver.py

Creates:
  workspace  lahore
  datastore  lulc_db   PostGIS, connecting as geoserver_ro (read-only, two tables only)
  layers     change_patches, hotspot_cells (vector, from PostGIS)
             class_2020, class_2021, class_2024, entropy_2024, change_2020_2024 (raster, GeoTIFF files in the results folder, if present)
             worldcover_2021 (raster, ../raw/worldcover_2021_grid.tif, if present)
  styles     landcover, change_patches, hotspots, entropy, worldcover, change

Standard library only. Untested against a live GeoServer in this repository's CI:
check each step's output the first time you run it.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

GS = os.environ.get("GEOSERVER_URL", "http://localhost:8080/geoserver").rstrip("/")
ADMIN_USER = os.environ.get("GEOSERVER_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("GEOSERVER_ADMIN_PASSWORD", "geoserver")
WS = os.environ.get("GEOSERVER_WORKSPACE", "lahore")
DB = {
    "host": os.environ.get("GEOSERVER_DB_HOST", "db"),  # the database as seen from the GeoServer container
    "port": os.environ.get("DB_PORT", "5432"),
    "database": os.environ.get("DB_NAME", "lulc"),
    "user": os.environ.get("GEOSERVER_DB_USER", "geoserver_ro"),
    "passwd": os.environ.get("GEOSERVER_DB_PASSWORD", "change-me-geoserver"),
}
RASTER_DIR_IN_CONTAINER = os.environ.get("GEOSERVER_RESULTS_DIR", "/opt/results")
RAW_DIR_IN_CONTAINER = os.environ.get("GEOSERVER_RAW_DIR", "/opt/raw")  # the raw folder, mounted next to the results folder
LOCAL_RESULTS_DIR = Path(os.environ.get("RESULTS_DIR", "data/outputs"))
LOCAL_RAW_DIR = Path(os.environ.get("RAW_DIR", str(LOCAL_RESULTS_DIR.parent / "raw")))
# layer name -> (file as seen by this script, file as seen by GeoServer)
RASTERS = {
    **{
        name: (LOCAL_RESULTS_DIR / f"{name}.tif", f"{RASTER_DIR_IN_CONTAINER}/{name}.tif")
        for name in ("class_2020", "class_2021", "class_2024", "entropy_2024", "change_2020_2024")
    },
    "worldcover_2021": (LOCAL_RAW_DIR / "worldcover_2021_grid.tif", f"{RAW_DIR_IN_CONTAINER}/worldcover_2021_grid.tif"),
}
STYLES = Path(__file__).parent / "styles"


def call(method, path, body=None, content_type="application/json", ok=(200, 201)):
    data = None
    if body is not None:
        data = json.dumps(body).encode() if content_type == "application/json" else body
    req = urllib.request.Request(f"{GS}/rest{path}", data=data, method=method)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{ADMIN_USER}:{ADMIN_PASSWORD}".encode()).decode())
    if data is not None:
        req.add_header("Content-Type", content_type)
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        if exc.code in ok:
            return exc.code
        detail = exc.read().decode(errors="replace")[:300]
        return f"{exc.code} {detail}"


def exists(path):
    return call("GET", path) == 200


def step(label, result):
    print(f"{label:<55} {result}")


def main():
    if not exists(f"/workspaces/{WS}"):
        step(f"workspace {WS}", call("POST", "/workspaces", {"workspace": {"name": WS}}))

    if not exists(f"/workspaces/{WS}/datastores/lulc_db"):
        params = {"entry": [{"@key": "dbtype", "$": "postgis"}, {"@key": "schema", "$": "public"}, {"@key": "Expose primary keys", "$": "true"}]}
        params["entry"] += [{"@key": k, "$": v} for k, v in DB.items()]
        step("datastore lulc_db (PostGIS, read-only role)", call("POST", f"/workspaces/{WS}/datastores", {"dataStore": {"name": "lulc_db", "connectionParameters": params}}))

    for name, table, title in [
        ("change_patches", "geodata_changepatch", "Change patches 2020-2024"),
        ("hotspot_cells", "geodata_hotspotcell", "Cropland to built-up, share per 1 km cell"),
    ]:
        if not exists(f"/workspaces/{WS}/datastores/lulc_db/featuretypes/{name}"):
            body = {"featureType": {"name": name, "nativeName": table, "title": title, "srs": "EPSG:4326"}}
            step(f"vector layer {name}", call("POST", f"/workspaces/{WS}/datastores/lulc_db/featuretypes", body))

    for style in ("landcover", "change_patches", "hotspots", "entropy", "worldcover", "change"):
        sld = (STYLES / f"{style}.sld").read_bytes()
        if exists(f"/workspaces/{WS}/styles/{style}"):
            step(f"style {style} (update)", call("PUT", f"/workspaces/{WS}/styles/{style}", sld, "application/vnd.ogc.sld+xml"))
        else:
            step(f"style {style}", call("POST", f"/workspaces/{WS}/styles?name={style}", sld, "application/vnd.ogc.sld+xml"))

    for name, (local, in_container) in RASTERS.items():
        if not local.exists():
            step(f"raster layer {name}", "skipped: file not produced yet")
            continue
        if not exists(f"/workspaces/{WS}/coveragestores/{name}"):
            store = {"coverageStore": {"name": name, "type": "GeoTIFF", "enabled": True, "workspace": WS, "url": f"file:{in_container}"}}
            step(f"coverage store {name}", call("POST", f"/workspaces/{WS}/coveragestores", store))
            # nativeName is the GeoTIFF file's base name (worldcover_2021_grid); the published name is the layer name.
            step(f"raster layer {name}", call("POST", f"/workspaces/{WS}/coveragestores/{name}/coverages", {"coverage": {"name": name, "nativeName": Path(in_container).stem, "title": name}}))

    # Bounds are read from the files, never typed in here. A layer republished after the study area changes keeps
    # its cached bounds until they are recalculated, so do that for every raster layer that exists.
    for name, (local, _) in RASTERS.items():
        if local.exists() and exists(f"/workspaces/{WS}/coveragestores/{name}/coverages/{name}"):
            step(f"recalculate bounds {name}", call("PUT", f"/workspaces/{WS}/coveragestores/{name}/coverages/{name}?recalculate=nativebbox,latlonbbox",
                                                    {"coverage": {"name": name, "enabled": True}}))

    defaults = {
        "change_patches": "change_patches",
        "hotspot_cells": "hotspots",
        "class_2020": "landcover",
        "class_2021": "landcover",
        "class_2024": "landcover",
        "entropy_2024": "entropy",
        "worldcover_2021": "worldcover",
        "change_2020_2024": "change",
    }
    for layer, style in defaults.items():
        if exists(f"/layers/{WS}:{layer}"):
            step(f"default style {layer} -> {style}", call("PUT", f"/layers/{WS}:{layer}", {"layer": {"defaultStyle": {"name": f"{WS}:{style}"}}}))

    print(f"\nCheck: {GS}/{WS}/wms?service=WMS&request=GetCapabilities")
    print("Then apply geoserver/security/layers.properties (see README) so only public layers are open to anonymous callers.")


if __name__ == "__main__":
    sys.exit(main())
