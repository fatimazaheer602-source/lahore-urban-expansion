"""Load administrative boundaries (for example geoBoundaries Pakistan ADM3, tehsils) into PostGIS.

    python manage.py load_admin_units ../data/raw/pak_adm3.geojson --name-field shapeName --level ADM3 \
        --in-aoi ../data/raw/aoi.geojson --replace

Only units that overlap --in-bbox (west,south,east,north) or intersect the --in-aoi polygon are kept, so a
national file can be loaded for one study area. (The first study box was --in-bbox 74.15,31.35,74.50,31.65.)
"""
from pathlib import Path

from django.contrib.gis.gdal import CoordTransform, DataSource, SpatialReference
from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.actor import acting_as
from geodata.models import AdminUnit


class Command(BaseCommand):
    help = "Load administrative units (polygons with a name field) for the dashboard choropleth."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--name-field", default="shapeName")
        parser.add_argument("--level", default="ADM3")
        parser.add_argument("--in-bbox", default="", help="west,south,east,north: keep only units overlapping this box")
        parser.add_argument("--in-aoi", default="", help="GeoJSON study-area polygon: keep only units that intersect it")
        parser.add_argument("--replace", action="store_true", help="Delete existing units first (demo units included)")

    @transaction.atomic
    def handle(self, *args, path, name_field, level, in_bbox, in_aoi, replace, **opts):
        source = Path(path)
        if not source.exists():
            raise CommandError(f"{source} not found")
        layer = DataSource(str(source))[0]
        if name_field not in layer.fields:
            raise CommandError(f"No field '{name_field}'. Fields are: {', '.join(layer.fields)}")
        transform = None if layer.srs is None or layer.srs.srid == 4326 else CoordTransform(layer.srs, SpatialReference(4326))
        box = None
        if in_bbox:
            box = Polygon.from_bbox(tuple(float(v) for v in in_bbox.split(",")))
            box.srid = 4326
        if in_aoi:
            from accounts.management.commands.set_work_zones import read_aoi
            box = read_aoi(Path(in_aoi))

        with acting_as("system"):
            if replace:
                AdminUnit.objects.all().delete()
            else:
                AdminUnit.objects.filter(is_demo=True).delete()
            kept = 0
            for feature in layer:
                geom = feature.geom
                if transform is not None:
                    geom.transform(transform)
                geom = geom.geos
                geom.srid = 4326
                if box is not None and not geom.intersects(box):
                    continue
                if geom.geom_type == "Polygon":
                    geom = MultiPolygon(geom, srid=4326)
                AdminUnit.objects.create(name=str(feature.get(name_field)), level=level, source=source.name, geom=geom)
                kept += 1
        self.stdout.write(self.style.SUCCESS(f"{kept} admin units loaded from {source.name} ({len(layer)} in the file)."))
