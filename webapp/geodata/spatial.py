"""Spatial SQL that runs inside PostGIS, next to the data.

Every area is measured after ST_Transform to UTM zone 43N (EPSG:32643). ST_Area on
EPSG:4326 returns square degrees: a number, but not an area.
"""
from django.conf import settings
from django.db import connection

M = settings.METRIC_SRID


def _rows(sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        cols = [c.name for c in cursor.description]
        return [dict(zip(cols, row)) for row in cursor.fetchall()]


def update_patch_areas(release_id: int) -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE geodata_changepatch SET area_m2 = ST_Area(ST_Transform(geom, {M})) WHERE release_id = %s",
            [release_id],
        )


def zone_stats(zone_id: int | None = None, from_class: str = "crop", to_class: str = "built"):
    """Spatial join: the zones and patches share no key, so location is the join."""
    sql = f"""
        SELECT z.id, z.name,
               COUNT(p.id) AS patches,
               COALESCE(SUM(ST_Area(ST_Transform(ST_Intersection(p.geom, z.geom), {M}))), 0) / 1e6 AS changed_km2,
               ST_Area(ST_Transform(z.geom, {M})) / 1e6 AS zone_km2
        FROM accounts_workzone z
        LEFT JOIN geodata_changepatch p
               ON ST_Intersects(z.geom, p.geom) AND p.from_class = %s AND p.to_class = %s
        {"WHERE z.id = %s" if zone_id is not None else ""}
        GROUP BY z.id, z.name, z.geom
        ORDER BY changed_km2 DESC
    """
    params = [from_class, to_class] + ([zone_id] if zone_id is not None else [])
    rows = _rows(sql, params)
    for row in rows:
        row["changed_share"] = row["changed_km2"] / row["zone_km2"] if row["zone_km2"] else 0
    return rows


def change_area_in_polygon(geojson_geometry: str):
    """Server-side analysis behind the change-area process (the WPS idea)."""
    sql = f"""
        WITH aoi AS (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326) AS geom)
        SELECT p.from_class, p.to_class,
               COUNT(*) AS patches,
               SUM(ST_Area(ST_Transform(ST_Intersection(p.geom, aoi.geom), {M}))) / 1e6 AS km2
        FROM geodata_changepatch p, aoi
        WHERE ST_Intersects(p.geom, aoi.geom)
        GROUP BY p.from_class, p.to_class
        ORDER BY km2 DESC
    """
    return _rows(sql, [geojson_geometry])


def build_hotspots(release_id: int, cell_size_m: int = 1000) -> int:
    """Aggregate cropland-to-built-up change onto a square grid built in PostGIS."""
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM geodata_hotspotcell WHERE release_id = %s", [release_id])
        cursor.execute(
            f"""
            WITH bounds AS (
                SELECT ST_Transform(ST_SetSRID(ST_Extent(geom)::geometry, 4326), {M}) AS g
                FROM geodata_changepatch WHERE release_id = %s
            ),
            grid AS (
                SELECT cell.i, cell.j, cell.geom
                FROM bounds, ST_SquareGrid(%s, bounds.g) AS cell
            ),
            converted AS (
                SELECT g.i, g.j, g.geom,
                       SUM(ST_Area(ST_Intersection(g.geom, ST_Transform(p.geom, {M})))) AS m2
                FROM grid g
                JOIN geodata_changepatch p
                  ON p.release_id = %s AND p.from_class = 'crop' AND p.to_class = 'built'
                 AND ST_Intersects(ST_Transform(g.geom, 4326), p.geom)
                GROUP BY g.i, g.j, g.geom
            )
            INSERT INTO geodata_hotspotcell (release_id, geom, converted_m2, cell_m2, share)
            SELECT %s, ST_Transform(geom, 4326), m2, ST_Area(geom), m2 / ST_Area(geom)
            FROM converted WHERE m2 > 0
            """,
            [release_id, cell_size_m, release_id, release_id],
        )
        return cursor.rowcount


def transitions(bbox=None):
    """Area and count of each class transition, optionally inside a bounding box (west, south, east, north)."""
    where, params = "", []
    if bbox is not None:
        where = "WHERE geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)"
        params = list(bbox)
    return _rows(
        f"""
        SELECT from_class, to_class, COUNT(*) AS patches, COALESCE(SUM(area_m2), 0) / 1e6 AS km2
        FROM geodata_changepatch {where}
        GROUP BY from_class, to_class
        ORDER BY km2 DESC
        """,
        params,
    )


def admin_unit_stats(from_class: str = "crop", to_class: str = "built", bbox=None):
    """Per admin unit: its area and the area that changed, all measured in UTM 43N.

    The point for each unit is ST_PointOnSurface, which always falls inside the polygon
    (a centroid can fall outside a curved or hollow shape).
    """
    where, params = "", [from_class, to_class]
    if bbox is not None:
        where = "WHERE u.geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)"
        params += list(bbox)
    return _rows(
        f"""
        SELECT u.id, u.name, u.level, u.is_demo,
               ST_AsGeoJSON(u.geom, 5) AS geom,
               ST_AsGeoJSON(ST_PointOnSurface(u.geom), 5) AS point,
               ST_Area(ST_Transform(u.geom, {M})) AS unit_m2,
               COALESCE(SUM(ST_Area(ST_Transform(ST_Intersection(p.geom, u.geom), {M}))), 0) AS changed_m2,
               COUNT(p.id) AS patches
        FROM geodata_adminunit u
        LEFT JOIN geodata_changepatch p
               ON ST_Intersects(u.geom, p.geom) AND p.from_class = %s AND p.to_class = %s
        {where}
        GROUP BY u.id
        ORDER BY u.name
        """,
        params,
    )
