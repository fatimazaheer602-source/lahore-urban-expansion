"""Load the pipeline's vector outputs into PostGIS.

Expects, in the results folder:
  change_patches.geojson    polygons with from_class, to_class, mean_confidence
  reference_points.geojson  points with sample_id, stratum, map_class_2020, map_class_2024 (optional file)
  validation_blocks.geojson polygons with block_id, fold (0 = locked test), n_test, accuracy, macro_f1 (optional file)
Reference points are matched by sample_id: existing points (for example the labelled R- points of the first
study box) are never deleted; points in the file are created or updated, and a point's final classes and
interpretations are left alone.
Patches, hotspot cells and validation blocks of earlier non-demo releases are removed, because the API and
the map show every release together and the new results cover the same area again. The earlier release
rows and all their reference points stay (pass --keep-previous-layers to keep their layers too).
Rasters (class_*.tif, prob_*.tif, entropy_2024.tif) stay as files: GeoServer serves
them as WMS and the pixel API reads them directly.
"""
from pathlib import Path

from django.conf import settings
from django.contrib.gis.gdal import CoordTransform, DataSource, SpatialReference
from django.contrib.gis.geos import MultiPolygon
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.actor import acting_as
from geodata import spatial
from geodata.models import LAND_CLASS_LABELS, ChangePatch, DataRelease, HotspotCell, ReferencePoint, ValidationBlock

WGS84 = SpatialReference(4326)


def features(path: Path):
    layer = DataSource(str(path))[0]
    transform = None if layer.srs is None or layer.srs.srid == 4326 else CoordTransform(layer.srs, WGS84)
    for feature in layer:
        geom = feature.geom
        if transform is not None:
            geom.transform(transform)
        yield feature, geom.geos


class Command(BaseCommand):
    help = "Load change patches and reference points from the pipeline outputs folder."

    def add_arguments(self, parser):
        parser.add_argument("folder", nargs="?", default=str(settings.RESULTS_DIR))
        parser.add_argument("--name", default="Pipeline results")
        parser.add_argument("--keep-previous-layers", action="store_true",
                            help="Keep the patches, hotspot cells and validation blocks of earlier real releases.")
        parser.add_argument("--keep-demo", action="store_true", help="Keep synthetic demo data loaded alongside.")

    @transaction.atomic
    def handle(self, *args, folder, name, keep_demo, keep_previous_layers, **opts):
        folder = Path(folder)
        patches_path = folder / "change_patches.geojson"
        if not patches_path.exists():
            raise CommandError(f"{patches_path} not found. Run pipeline/06_change_and_area.py first.")
        with acting_as("system"):
            if not keep_demo:
                # a real point that sits in a demo release must survive the delete (release is nullable)
                ReferencePoint.objects.filter(release__is_demo=True).exclude(sample_id__startswith="DEMO-").update(release=None)
                DataRelease.objects.filter(is_demo=True).delete()
            previous = list(DataRelease.objects.filter(is_demo=False).values_list("pk", flat=True))
            release = DataRelease.objects.create(name=name, is_demo=False, notes=f"Loaded from {folder}")
            if previous and not keep_previous_layers:
                for model in (ChangePatch, HotspotCell, ValidationBlock):
                    model.objects.filter(release_id__in=previous).delete()
                self.stdout.write(f"Removed the layers of {len(previous)} earlier release(s); their reference points stay.")
            batch = []
            for feature, geom in features(patches_path):
                if geom.geom_type == "Polygon":
                    geom = MultiPolygon(geom, srid=4326)
                frm, to = str(feature.get("from_class")), str(feature.get("to_class"))
                if frm not in LAND_CLASS_LABELS or to not in LAND_CLASS_LABELS:
                    raise CommandError(f"Unknown class in feature {feature.fid}: {frm} -> {to}")
                conf = feature.get("mean_confidence") if "mean_confidence" in feature.fields else None
                batch.append(ChangePatch(release=release, geom=geom, from_class=frm, to_class=to, mean_confidence=conf))
            ChangePatch.objects.bulk_create(batch, batch_size=2000)
            spatial.update_patch_areas(release.pk)
            cells = spatial.build_hotspots(release.pk)
            self.stdout.write(f"{len(batch)} change patches, {cells} hotspot cells.")

            points_path = folder / "reference_points.geojson"
            if points_path.exists():
                n = 0
                for feature, geom in features(points_path):
                    ReferencePoint.objects.update_or_create(
                        sample_id=str(feature.get("sample_id")),
                        defaults={
                            "release": release,
                            "geom": geom,
                            "stratum": str(feature.get("stratum")),
                            "map_class_2020": str(feature.get("map_class_2020") or ""),
                            "map_class_2024": str(feature.get("map_class_2024") or ""),
                        },
                    )
                    n += 1
                self.stdout.write(f"{n} reference points.")

            blocks_path = folder / "validation_blocks.geojson"
            if blocks_path.exists():
                blocks = []
                for feature, geom in features(blocks_path):
                    if geom.geom_type == "MultiPolygon" and len(geom) == 1:
                        geom = geom[0]
                    fields = feature.fields
                    blocks.append(
                        ValidationBlock(
                            release=release,
                            block_id=str(feature.get("block_id")),
                            fold=int(feature.get("fold")),
                            n_test=int(feature.get("n_test")) if "n_test" in fields else 0,
                            accuracy=feature.get("accuracy") if "accuracy" in fields else None,
                            macro_f1=feature.get("macro_f1") if "macro_f1" in fields else None,
                            geom=geom,
                        )
                    )
                ValidationBlock.objects.bulk_create(blocks)
                self.stdout.write(f"{len(blocks)} validation blocks.")
        self.stdout.write(self.style.SUCCESS(f"Release '{release.name}' loaded."))
