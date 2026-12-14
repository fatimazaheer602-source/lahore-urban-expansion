"""Lab 5 API conventions, the Explore and Validation dashboards, and their loaders."""
import json
import tempfile
from pathlib import Path

from django.contrib.gis.geos import MultiPolygon, Polygon
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.test import override_settings
from django.urls import reverse

from accounts.actor import acting_as, set_actor
from geodata.models import AdminUnit, ValidationBlock

from .base import ProjectTestCase


def unit(name, west, south, east, north, demo=False):
    return AdminUnit.objects.create(
        name=name, level="ADM3", is_demo=demo, geom=MultiPolygon(Polygon.from_bbox((west, south, east, north)), srid=4326)
    )


class Lab5ApiTests(ProjectTestCase):
    def test_in_bbox_keeps_overlapping_features(self):
        client = self.as_user("viewer")
        # A box that only clips the corner of the west patch still returns it (bbox_filter_include_overlapping).
        fc = client.get(reverse("api:patches") + "?format=geojson&in_bbox=74.2505,31.4505,74.30,31.50").json()
        self.assertEqual([f["id"] for f in fc["features"]], [self.patch_w.pk])
        self.assertEqual(fc["numberMatched"], 1)

    def test_distance_filter_in_metres(self):
        client = self.as_user("viewer")
        url = reverse("api:patches") + "?dist={}&point=74.25,31.45"
        self.assertEqual([p["id"] for p in client.get(url.format(500)).json()], [self.patch_w.pk])
        self.assertEqual(client.get(url.format(50)).status_code, 200)
        far = {p["id"] for p in client.get(url.format(25000)).json()}
        self.assertIn(self.patch_e.pk, far)  # the east patch is about 15 km away

    def test_attribute_filter(self):
        rows = self.as_user("viewer").get(reverse("api:patches") + "?to_class=bare").json()
        self.assertEqual([r["id"] for r in rows], [self.patch_e2.pk])

    def test_limit_is_capped(self):
        fc = self.as_user("viewer").get(reverse("api:patches") + "?format=geojson&limit=1").json()
        self.assertEqual((fc["numberReturned"], fc["numberMatched"]), (1, 3))
        self.assertEqual(self.as_user("viewer").get(reverse("api:patches") + "?limit=abc").status_code, 400)

    def test_geojson_coordinates_are_rounded(self):
        fc = self.as_user("viewer").get(reverse("api:patches") + "?format=geojson&limit=1").json()
        x = fc["features"][0]["geometry"]["coordinates"][0][0][0][0]
        self.assertLessEqual(len(str(x).split(".")[1]), 6)

    def test_accept_header_must_match_format(self):
        client = self.as_user("viewer")
        ok = client.get(reverse("api:patches") + "?format=geojson", HTTP_ACCEPT="application/geo+json")
        self.assertEqual(ok.status_code, 200)
        clash = client.get(reverse("api:patches") + "?format=geojson", HTTP_ACCEPT="application/json")
        self.assertEqual(clash.status_code, 406)  # why common.js sets Accept from ?format=


class TransitionTests(ProjectTestCase):
    def test_transitions_sum_patch_areas(self):
        rows = self.as_user("viewer").get(reverse("api:transitions")).json()
        kinds = {(r["from_class"], r["to_class"]): r for r in rows}
        self.assertEqual(kinds[("crop", "built")]["patches"], 2)
        self.assertEqual(kinds[("crop", "bare")]["patches"], 1)
        inside = self.as_user("viewer").get(reverse("api:transitions") + "?in_bbox=74.2,31.4,74.3,31.5").json()
        self.assertEqual([(r["from_class"], r["patches"]) for r in inside], [("crop", 1)])

    def test_transitions_need_a_role(self):
        self.assertEqual(self.client.get(reverse("api:transitions")).status_code, 401)


class AdminUnitTests(ProjectTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        with acting_as("system"):
            cls.u_west = unit("West unit", 74.20, 31.40, 74.30, 31.50)
            cls.u_east = unit("East unit", 74.35, 31.45, 74.45, 31.55)
            cls.u_empty = unit("Empty unit", 74.15, 31.60, 74.20, 31.65)

    def test_public_and_rates_in_metres(self):
        rows = {r["name"]: r for r in self.client.get(reverse("api:admin-units")).json()}
        west = rows["West unit"]
        from geodata.models import ChangePatch

        self.assertAlmostEqual(west["changed_ha"], ChangePatch.objects.get(pk=self.patch_w.pk).area_m2 / 1e4, delta=0.05)
        # 0.1 deg x 0.1 deg at 31.45 N is about 9.5 km x 11.1 km
        self.assertAlmostEqual(west["unit_km2"], 105, delta=4)
        self.assertAlmostEqual(west["changed_rate"], west["changed_ha"] / (west["unit_km2"] * 100), delta=1e-4)
        self.assertEqual(rows["Empty unit"]["changed_ha"], 0)
        bare = {r["name"]: r for r in self.client.get(reverse("api:admin-units") + "?to_class=bare").json()}
        self.assertEqual(bare["West unit"]["changed_ha"], 0)
        self.assertGreater(bare["East unit"]["changed_ha"], 0)

    def test_points_fall_inside_their_unit(self):
        fc = self.client.get(reverse("api:admin-units") + "?format=geojson&points=1").json()
        from django.contrib.gis.geos import GEOSGeometry

        for f in fc["features"]:
            pt = GEOSGeometry(json.dumps(f["geometry"]), srid=4326)
            self.assertTrue(AdminUnit.objects.get(pk=f["id"]).geom.contains(pt), f["properties"]["name"])

    def test_bad_class_is_refused(self):
        self.assertEqual(self.client.get(reverse("api:admin-units") + "?from_class=castle").status_code, 400)

    def test_only_batch_jobs_write_units(self):
        set_actor(self.users["reviewer"])
        with self.assertRaises(DatabaseError), transaction.atomic():
            unit("Sneaky", 74.2, 31.4, 74.21, 31.41)

    def test_loader_keeps_units_in_box_and_replaces_demo(self):
        with acting_as("system"):
            unit("Demo unit A1", 74.2, 31.4, 74.3, 31.5, demo=True)
        geojson = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"shapeName": "Inside"},
                 "geometry": {"type": "Polygon", "coordinates": [[[74.2, 31.4], [74.3, 31.4], [74.3, 31.5], [74.2, 31.4]]]}},
                {"type": "Feature", "properties": {"shapeName": "Far away"},
                 "geometry": {"type": "Polygon", "coordinates": [[[67.0, 25.0], [67.1, 25.0], [67.1, 25.1], [67.0, 25.0]]]}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "units.geojson"
            path.write_text(json.dumps(geojson))
            call_command("load_admin_units", str(path), "--in-bbox", "74.15,31.35,74.50,31.65", stdout=open("/dev/null", "w"))
        names = set(AdminUnit.objects.values_list("name", flat=True))
        self.assertIn("Inside", names)
        self.assertNotIn("Far away", names)
        self.assertNotIn("Demo unit A1", names)


class ValidationTests(ProjectTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        with acting_as("system"):
            for i, (fold, acc) in enumerate([(0, 0.71), (1, 0.93), (2, 0.88)]):
                ValidationBlock.objects.create(
                    release=cls.release, block_id=f"B{i}", fold=fold, n_test=500, accuracy=acc, macro_f1=acc - 0.05,
                    geom=Polygon.from_bbox((74.2 + i * 0.02, 31.4, 74.22 + i * 0.02, 31.42)),
                )

    def test_blocks_api(self):
        self.assertEqual(self.client.get(reverse("api:validation-blocks")).status_code, 401)
        fc = self.as_user("viewer").get(reverse("api:validation-blocks") + "?format=geojson").json()
        self.assertEqual(len(fc["features"]), 3)
        test_blocks = self.as_user("viewer").get(reverse("api:validation-blocks") + "?fold=0").json()
        self.assertEqual([b["block_id"] for b in test_blocks], ["B0"])

    def test_page_without_and_with_metrics(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(RESULTS_DIR=Path(tmp)):
            page = self.as_user("viewer").get(reverse("portal:validation"))
            self.assertContains(page, "metrics.json is not in the results folder yet")
            from geodata import demo_ml
            import random

            demo_ml.write_metrics(Path(tmp) / "metrics.json", random.Random(1))
            page = self.as_user("viewer").get(reverse("portal:validation"))
            self.assertContains(page, "Synthetic numbers")
            self.assertContains(page, 'id="metrics-data"')

    def test_demo_metrics_are_internally_consistent(self):
        import random

        from geodata import demo_ml

        m = demo_ml.demo_metrics(random.Random(1))
        built = m["per_class"][0]
        cm = m["confusion_matrix"]
        self.assertAlmostEqual(built["recall"], cm[0][0] / sum(cm[0]), places=3)
        self.assertAlmostEqual(built["precision"], cm[0][0] / sum(r[0] for r in cm), places=3)


class LoadResultsTests(ProjectTestCase):
    def test_validation_blocks_load(self):
        blocks = {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"block_id": "X1", "fold": 0, "n_test": 10, "accuracy": 0.8, "macro_f1": 0.7},
                          "geometry": {"type": "Polygon", "coordinates": [[[74.2, 31.4], [74.22, 31.4], [74.22, 31.42], [74.2, 31.42], [74.2, 31.4]]]}}],
        }
        patches = {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "properties": {"from_class": "crop", "to_class": "built", "mean_confidence": 0.9},
                          "geometry": {"type": "Polygon", "coordinates": [[[74.2, 31.4], [74.201, 31.4], [74.201, 31.401], [74.2, 31.401], [74.2, 31.4]]]}}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "validation_blocks.geojson").write_text(json.dumps(blocks))
            Path(tmp, "change_patches.geojson").write_text(json.dumps(patches))
            call_command("load_results", tmp, stdout=open("/dev/null", "w"))
        block = ValidationBlock.objects.get(block_id="X1")
        self.assertEqual((block.fold, block.accuracy), (0, 0.8))


class DashboardPageTests(ProjectTestCase):
    def test_pages_render_and_are_protected(self):
        for name in ("portal:explore", "portal:validation"):
            self.assertEqual(self.as_user("viewer").get(reverse(name)).status_code, 200, name)
            self.assertEqual(self.as_user("registered").get(reverse(name)).status_code, 403, name)
