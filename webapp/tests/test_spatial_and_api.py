"""Spatial database behaviour and REST representations."""
import tempfile
from pathlib import Path

from django.contrib.gis.gdal import GDALRaster
from django.db import connection
from django.test import override_settings
from django.urls import reverse

from geodata import spatial
from geodata.models import ChangePatch, HotspotCell

from .base import ProjectTestCase


class SpatialTests(ProjectTestCase):
    def test_area_is_measured_in_metres_not_degrees(self):
        with connection.cursor() as c:
            c.execute("SELECT ST_Area(geom), area_m2 FROM geodata_changepatch WHERE id=%s", [self.patch_w.pk])
            degrees, metres = c.fetchone()
        self.assertLess(degrees, 1e-4)  # 'square degrees': meaningless as an area
        # 0.002° × 0.002° at 31.45°N is roughly 222 m × 190 m.
        self.assertAlmostEqual(metres / 1e4, 4.2, delta=0.3)

    def test_spatial_join_by_zone(self):
        rows = {r["name"]: r for r in spatial.zone_stats()}
        self.assertEqual(rows["West"]["patches"], 1)
        self.assertEqual(rows["East"]["patches"], 1)  # the crop→bare patch is excluded by the filter
        self.assertAlmostEqual(rows["West"]["changed_km2"] * 1e6, ChangePatch.objects.get(pk=self.patch_w.pk).area_m2, delta=1)

    def test_hotspot_grid_is_built_in_the_database(self):
        cells = HotspotCell.objects.all()
        self.assertGreater(cells.count(), 0)
        self.assertTrue(all(0 < c.share <= 1 for c in cells))
        total = sum(c.converted_m2 for c in cells)
        expected = sum(p.area_m2 for p in ChangePatch.objects.filter(from_class="crop", to_class="built"))
        self.assertAlmostEqual(total, expected, delta=expected * 0.01)

    def test_bbox_filter_uses_location(self):
        client = self.as_user("viewer")
        ids = {p["id"] for p in client.get(reverse("api:patches") + "?in_bbox=74.2,31.4,74.3,31.5").json()}
        self.assertEqual(ids, {self.patch_w.pk})

    def test_spatial_index_exists(self):
        with connection.cursor() as c:
            c.execute("SELECT indexdef FROM pg_indexes WHERE tablename='geodata_changepatch'")
            defs = " ".join(r[0] for r in c.fetchall()).lower()
        self.assertIn("gist", defs)


class ProcessTests(ProjectTestCase):
    url = None

    def setUp(self):
        super().setUp()
        self.url = reverse("api:process-execute", args=["change-area"])

    def polygon(self, x0, y0, x1, y1):
        return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}

    def test_describe_then_execute(self):
        describe = self.client.get(reverse("api:process", args=["change-area"])).json()
        self.assertIn("geometry", describe["inputs"])
        resp = self.as_user("viewer").post(self.url, {"geometry": self.polygon(74.35, 31.45, 74.45, 31.55)}, content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        kinds = {(t["from_class"], t["to_class"]) for t in resp.json()["outputs"]["transitions"]}
        self.assertEqual(kinds, {("crop", "built"), ("crop", "bare")})

    def test_inputs_are_validated(self):
        client = self.as_user("viewer")
        point = {"type": "Point", "coordinates": [74.3, 31.5]}
        self.assertEqual(client.post(self.url, {"geometry": point}, content_type="application/json").status_code, 400)
        huge = self.polygon(70, 28, 76, 34)
        self.assertEqual(client.post(self.url, {"geometry": huge}, content_type="application/json").status_code, 400)
        anonymous = self.client_class()
        self.assertEqual(anonymous.post(self.url, {"geometry": self.polygon(74.3, 31.4, 74.4, 31.5)}, content_type="application/json").status_code, 401)


class RepresentationTests(ProjectTestCase):
    def test_one_resource_two_representations(self):
        client = self.as_user("viewer")
        url = reverse("api:patch", args=[self.patch_w.pk])
        as_json = client.get(url, HTTP_ACCEPT="application/json")
        as_geojson = client.get(url, HTTP_ACCEPT="application/geo+json")
        self.assertEqual(as_json["Content-Type"], "application/json")
        self.assertEqual(as_geojson["Content-Type"], "application/geo+json")
        self.assertNotIn("geometry", as_json.json())
        self.assertEqual(as_geojson.json()["geometry"]["type"], "MultiPolygon")
        self.assertEqual(client.get(url + "?format=geojson").json()["type"], "Feature")

    def test_methods_carry_the_operation(self):
        client = self.as_user("reviewer")
        self.assertEqual(client.put(reverse("api:patches"), {}, content_type="application/json").status_code, 405)

    def test_catalogue_lists_services(self):
        body = self.client.get(reverse("api:catalogue")).json()
        self.assertIn("wms_capabilities", body["ogc_services"])
        self.assertIn("processes", body["rest_resources"])


class PixelTests(ProjectTestCase):
    def make_raster(self, folder: Path, name: str, values_per_band):
        GDALRaster(
            {
                "driver": "GTiff",
                "name": str(folder / name),
                "srid": 32643,
                "width": 4,
                "height": 4,
                "origin": [420000, 3485000],
                "scale": [10, -10],
                "datatype": 1,
                "bands": [{"data": [v] * 16} for v in values_per_band],
            }
        )

    def test_reads_probabilities_from_the_rasters(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.make_raster(folder, "prob_2020.tif", [5, 80, 5, 5, 5])
            self.make_raster(folder, "prob_2024.tif", [70, 20, 5, 3, 2])
            self.make_raster(folder, "entropy_2024.tif", [42])
            with override_settings(RESULTS_DIR=folder):
                client = self.as_user("viewer")
                # The centre of the 40 m test raster, converted back to lon/lat.
                from django.contrib.gis.geos import Point

                p = Point(420020, 3484980, srid=32643)
                p.transform(4326)
                body = client.get(reverse("api:pixel") + f"?lat={p.y}&lon={p.x}").json()
                outside = client.get(reverse("api:pixel") + "?lat=31.0&lon=73.0").json()
        self.assertTrue(body["inside"])
        self.assertEqual(body["2020"]["class"], "crop")
        self.assertEqual(body["2024"]["class"], "built")
        self.assertTrue(body["changed"])
        self.assertEqual(body["uncertainty_2024"], 42)
        self.assertFalse(outside["inside"])


class PageTests(ProjectTestCase):
    def test_labelling_flow_through_the_web_form(self):
        from accounts.actor import acting_as

        with acting_as("system"):
            self.label_w.delete()
        client = self.as_user("interp_w")
        url = reverse("portal:label_point", args=[self.point_w.pk, 2020])
        page = client.get(url)
        self.assertContains(page, "hidden until you submit")
        self.assertNotContains(page, "The map says")
        resp = client.post(url, {"reference_class": "crop", "imagery_source": "wayback", "confidence": "high", "comment": ""})
        self.assertEqual(resp.status_code, 302)
        # Outside the zone: refused.
        self.assertEqual(client.get(reverse("portal:label_point", args=[self.point_e.pk, 2020])).status_code, 403)

    def test_review_resolves_with_reason(self):
        client = self.as_user("reviewer")
        resp = client.post(
            reverse("portal:review_point", args=[self.point_w.pk]),
            {"final_class_2020": "crop", "final_class_2024": "built", "reason": "Both interpreters agree"},
        )
        self.assertEqual(resp.status_code, 302)
        self.point_w.refresh_from_db()
        self.assertEqual(self.point_w.final_class_2024, "built")
        self.assertIsNotNone(self.point_w.resolved_at)

    def test_pages_render_for_their_roles(self):
        for who, url in [
            ("viewer", "portal:map"),
            ("viewer", "portal:results"),
            ("interp_w", "portal:label_queue"),
            ("reviewer", "portal:review_list"),
            ("admin", "portal:audit"),
        ]:
            self.assertEqual(self.as_user(who).get(reverse(url)).status_code, 200, f"{who} {url}")
        for url in ("portal:home", "portal:services", "accounts:login", "accounts:signup"):
            self.assertEqual(self.client_class().get(reverse(url)).status_code, 200, url)



class PixelNoDataTests(ProjectTestCase):
    make_raster = PixelTests.make_raster

    def test_all_zero_probabilities_count_as_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.make_raster(folder, "prob_2020.tif", [0, 0, 0, 0, 0])
            self.make_raster(folder, "prob_2024.tif", [0, 0, 0, 0, 0])
            self.make_raster(folder, "entropy_2024.tif", [0])
            with override_settings(RESULTS_DIR=folder):
                from django.contrib.gis.geos import Point

                p = Point(420020, 3484980, srid=32643)
                p.transform(4326)
                body = self.as_user("viewer").get(reverse("api:pixel") + f"?lat={p.y}&lon={p.x}").json()
        self.assertFalse(body["inside"])
