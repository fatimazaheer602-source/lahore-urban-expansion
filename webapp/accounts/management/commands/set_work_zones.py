"""Set the two work zones from the study-area polygon, split at one meridian.

    python manage.py set_work_zones --aoi ../data/raw/aoi.geojson --split-lon 74.325 [--dry-run]

"West zone" becomes the part of the study area west of --split-lon and "East zone" the part east of it.
The zones are updated in place (matched by name), so users keep their assigned zone. A zone that does not
exist yet is created. Nothing else is touched.
"""
from pathlib import Path

from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management.base import BaseCommand, CommandError

from accounts.actor import acting_as
from accounts.models import WorkZone


def read_aoi(path: Path):
    """The first polygon feature of a GeoJSON file (EPSG:4326) as a GEOS geometry."""
    import json

    data = json.loads(path.read_text())
    feature = data["features"][0] if data.get("type") == "FeatureCollection" else data
    geom = GEOSGeometry(json.dumps(feature.get("geometry", feature)), srid=4326)
    return geom if geom.valid else geom.buffer(0)


def as_multipolygon(geom):
    if geom.geom_type == "Polygon":
        return MultiPolygon(geom, srid=4326)
    parts = [g for g in geom if g.geom_type == "Polygon"] if geom.geom_type in ("MultiPolygon", "GeometryCollection") else []
    if not parts:
        raise CommandError("A zone came out empty: check --split-lon against the study area.")
    return MultiPolygon(*parts, srid=4326)


def split_zones(aoi, split_lon):
    """(west, east) MultiPolygons: the study area on either side of the meridian split_lon."""
    minx, miny, maxx, maxy = aoi.extent
    if not minx < split_lon < maxx:
        raise CommandError(f"--split-lon {split_lon} is outside the study area ({minx:.4f} to {maxx:.4f} E).")
    west = Polygon.from_bbox((minx - 1, miny - 1, split_lon, maxy + 1))
    east = Polygon.from_bbox((split_lon, miny - 1, maxx + 1, maxy + 1))
    west.srid = east.srid = 4326
    return as_multipolygon(aoi.intersection(west)), as_multipolygon(aoi.intersection(east))


class Command(BaseCommand):
    help = "Set West zone and East zone to the study area west and east of a meridian."

    def add_arguments(self, parser):
        parser.add_argument("--aoi", required=True, help="GeoJSON file with the study-area polygon (EPSG:4326)")
        parser.add_argument("--split-lon", type=float, default=74.325)
        parser.add_argument("--west-name", default="West zone")
        parser.add_argument("--east-name", default="East zone")
        parser.add_argument("--dry-run", action="store_true", help="Only print the zone sizes")

    def handle(self, *args, aoi, split_lon, west_name, east_name, dry_run, **opts):
        path = Path(aoi)
        if not path.exists():
            raise CommandError(f"{path} not found")
        west, east = split_zones(read_aoi(path), split_lon)
        for name, geom in ((west_name, west), (east_name, east)):
            km2 = geom.transform(32643, clone=True).area / 1e6
            self.stdout.write(f"{name}: {km2:.1f} km2, lon {geom.extent[0]:.4f} to {geom.extent[2]:.4f}")
        if dry_run:
            return
        with acting_as("system"):
            for name, geom in ((west_name, west), (east_name, east)):
                WorkZone.objects.update_or_create(name=name, defaults={"geom": geom})
        self.stdout.write(self.style.SUCCESS("Work zones updated."))
