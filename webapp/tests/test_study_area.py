"""Study area with a core and a ring: set_work_zones, and load_results keeping an earlier release's reference points."""
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.contrib.gis.geos import GEOSGeometry, Point

from accounts.actor import acting_as
from accounts.models import WorkZone
from geodata.models import ChangePatch, DataRelease, HotspotCell, ReferencePoint, ValidationBlock
from tests.base import ProjectTestCase, square

AOI = [[73.98, 31.24], [74.65, 31.24], [74.65, 31.73], [74.0, 31.73], [73.98, 31.24]]


def write_aoi(folder):
    path = Path(folder, "aoi.geojson")
    feature = {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [AOI]}}
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [feature]}))
    return path


class SetWorkZonesTests(ProjectTestCase):
    def run_command(self, *args):
        with tempfile.TemporaryDirectory() as tmp:
            call_command("set_work_zones", "--aoi", str(write_aoi(tmp)), *args, stdout=StringIO())

    def test_zones_become_the_study_area_split_at_the_meridian(self):
        self.run_command("--split-lon", "74.325")
        # zones are matched by name: the fixture's "West" and "East" are untouched, the two named zones are created
        self.assertEqual(sorted(WorkZone.objects.values_list("name", flat=True)), ["East", "East zone", "West", "West zone"])

    def test_existing_zones_are_updated_in_place(self):
        with acting_as("system"):
            west = WorkZone.objects.create(name="West zone", geom=self.west.geom)
            east = WorkZone.objects.create(name="East zone", geom=self.east.geom)
        self.run_command("--split-lon", "74.325")
        west.refresh_from_db()
        east.refresh_from_db()
        self.assertEqual(WorkZone.objects.filter(name__endswith=" zone").count(), 2)
        self.assertAlmostEqual(west.geom.extent[0], 73.98, places=4)
        self.assertAlmostEqual(west.geom.extent[2], 74.325, places=4)
        self.assertAlmostEqual(east.geom.extent[0], 74.325, places=4)
        self.assertAlmostEqual(east.geom.extent[2], 74.65, places=4)
        self.assertTrue(west.geom.contains(Point(74.1, 31.4, srid=4326)))
        self.assertTrue(east.geom.contains(Point(74.55, 31.4, srid=4326)))
        self.assertFalse(west.geom.intersects(Point(74.5, 31.4, srid=4326)))
        total = west.geom.transform(32643, clone=True).area + east.geom.transform(32643, clone=True).area
        whole = GEOSGeometry(json.dumps({"type": "Polygon", "coordinates": [AOI]}), srid=4326).transform(32643, clone=True).area
        self.assertAlmostEqual(total / whole, 1.0, places=4)

    def test_split_outside_the_area_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_command("--split-lon", "75.5")

    def test_dry_run_changes_nothing(self):
        before = list(WorkZone.objects.values_list("name", flat=True))
        self.run_command("--dry-run")
        self.assertEqual(list(WorkZone.objects.values_list("name", flat=True)), before)


class LoadResultsKeepsPointsTests(ProjectTestCase):
    def results_folder(self, tmp, points):
        feature = lambda lon, lat: {"type": "Feature", "properties": {"from_class": "crop", "to_class": "built", "mean_confidence": 0.9},  # noqa: E731
                                    "geometry": {"type": "Polygon", "coordinates": [[[lon, lat], [lon + .001, lat], [lon + .001, lat + .001], [lon, lat + .001], [lon, lat]]]}}
        Path(tmp, "change_patches.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [feature(74.0, 31.3)]}))
        pts = [{"type": "Feature", "properties": {"sample_id": sid, "stratum": stratum, "map_class_2020": "crop", "map_class_2024": "built"},
                "geometry": {"type": "Point", "coordinates": [lon, lat]}} for sid, stratum, lon, lat in points]
        Path(tmp, "reference_points.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": pts}))

    def setUp(self):
        super().setUp()
        with acting_as("system"):
            self.old = DataRelease.objects.create(name="first box", is_demo=False)
            ChangePatch.objects.create(release=self.old, geom=square(74.25, 31.45), from_class="crop", to_class="built")
            ValidationBlock.objects.create(release=self.old, block_id="B00_00", fold=0, geom=square(74.25, 31.45).convex_hull)
            self.r_point = ReferencePoint.objects.create(
                release=self.old, sample_id="R-0001", geom=Point(74.3, 31.5, srid=4326), stratum="map2024_built",
                map_class_2020="crop", map_class_2024="built", final_class_2020="crop", final_class_2024="built")
            # a real point that was filed under the synthetic demo release must survive too
            self.stray = ReferencePoint.objects.create(
                release=self.release, sample_id="R-0002", geom=Point(74.31, 31.5, srid=4326), stratum="map2024_crop",
                final_class_2024="crop")

    def load(self, points, *args):
        with tempfile.TemporaryDirectory() as tmp:
            self.results_folder(tmp, points)
            call_command("load_results", tmp, "--name", "widened", *args, stdout=StringIO())

    def test_old_points_and_release_survive_and_ring_points_are_added(self):
        self.load([("G-0001", "ring_map2024_built", 74.01, 31.3)])
        self.assertTrue(DataRelease.objects.filter(pk=self.old.pk).exists())
        kept = ReferencePoint.objects.get(sample_id="R-0001")
        self.assertEqual((kept.release_id, kept.final_class_2020, kept.final_class_2024), (self.old.pk, "crop", "built"))
        self.assertTrue(ReferencePoint.objects.filter(sample_id="R-0002").exists())      # was in the demo release
        ring = ReferencePoint.objects.get(sample_id="G-0001")
        self.assertEqual(ring.release.name, "widened")
        self.assertEqual(ring.final_class_2024, "")
        self.assertEqual(ReferencePoint.objects.filter(sample_id__startswith="R-").count(), 2)

    def test_previous_layers_are_replaced_so_patches_are_not_doubled(self):
        self.load([("G-0001", "ring_map2024_built", 74.01, 31.3)])
        self.assertEqual(list(ChangePatch.objects.values_list("release__name", flat=True)), ["widened"])
        self.assertEqual(ValidationBlock.objects.count(), 0)
        self.assertEqual(HotspotCell.objects.exclude(release__name="widened").count(), 0)

    def test_keep_previous_layers(self):
        self.load([("G-0001", "ring_map2024_built", 74.01, 31.3)], "--keep-previous-layers")
        self.assertEqual(ChangePatch.objects.filter(release=self.old).count(), 1)

    def test_a_point_in_the_file_is_updated_not_duplicated_and_keeps_its_labels(self):
        self.load([("R-0001", "map2024_built", 74.3, 31.5)])
        self.assertEqual(ReferencePoint.objects.filter(sample_id="R-0001").count(), 1)
        self.assertEqual(ReferencePoint.objects.get(sample_id="R-0001").final_class_2024, "built")


class StudyAreaEndpointTests(ProjectTestCase):
    def test_serves_the_outline_as_one_feature(self):
        from django.test import override_settings
        from django.urls import reverse

        with tempfile.TemporaryDirectory() as tmp, override_settings(AOI_PATH=write_aoi(tmp)):
            body = self.as_user("viewer").get(reverse("api:study-area")).json()
        self.assertEqual(len(body["features"]), 1)
        self.assertEqual(body["features"][0]["geometry"]["type"], "Polygon")

    def test_missing_file_is_404_and_login_is_required(self):
        from django.test import override_settings
        from django.urls import reverse

        with override_settings(AOI_PATH=Path("/nonexistent/aoi.geojson")):
            self.assertEqual(self.as_user("viewer").get(reverse("api:study-area")).status_code, 404)
        self.client.logout()
        self.assertIn(self.client.get(reverse("api:study-area")).status_code, (401, 403))


class MapPageTests(ProjectTestCase):
    def page(self, user, metrics=None):
        import json as _json
        from django.test import override_settings
        from django.urls import reverse

        with tempfile.TemporaryDirectory() as tmp, override_settings(RESULTS_DIR=Path(tmp)):
            if metrics is not None:
                Path(tmp, "metrics.json").write_text(_json.dumps(metrics))
            return self.as_user(user).get(reverse("portal:map"))

    def test_accuracy_comes_from_metrics_and_is_omitted_without_it(self):
        with_m = self.page("viewer", {"area_estimate": {"map2024": {"overall_accuracy": {"value": 0.7771}}}})
        self.assertContains(with_m, 'data-accuracy="77.7"')
        self.assertNotContains(self.page("viewer"), "data-accuracy")
        self.assertNotContains(self.page("viewer", {"area_estimate": None}), "data-accuracy")

    def test_work_zones_only_for_roles_that_label_or_review(self):
        self.assertNotContains(self.page("viewer"), "data-zones")
        self.assertContains(self.page("interp_w"), "data-zones")
        self.assertContains(self.page("reviewer"), "data-zones")

    def test_page_offers_one_main_layer_choice(self):
        page = self.page("viewer")
        self.assertContains(page, "Predicted change 2020→2024")
        self.assertContains(page, "reference data, not a prediction")
        self.assertNotContains(page, "layer-kind")
