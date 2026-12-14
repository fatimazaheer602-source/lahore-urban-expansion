"""Review point page: comparison table, imagery chip and resolve-form initial values."""
import tempfile
from pathlib import Path

from django.contrib.gis.geos import Point
from django.test import override_settings
from django.urls import reverse

from accounts.actor import acting_as
from geodata.models import Interpretation, ReferencePoint

from .base import ProjectTestCase


class ReviewPointTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.w, self.e = self.users["interp_w"], self.users["interp_e"]
        with acting_as("system"):
            self.p = ReferencePoint.objects.create(sample_id="RP-1", geom=Point(74.25, 31.45, srid=4326), stratum="crop_to_built", map_class_2020="crop", map_class_2024="crop")
            self.label(self.p, self.w, 2020, "crop")
            self.label(self.p, self.w, 2024, "built")
            self.label(self.p, self.e, 2024, "bare")

    def label(self, point, user, year, cls):
        Interpretation.objects.create(point=point, interpreter=user, year=year, reference_class=cls, imagery_source="wayback", confidence="high")

    def get(self, who="reviewer"):
        return self.as_user(who).get(reverse("portal:review_point", args=[self.p.pk]))

    def test_shows_map_and_interpreter_classes_with_mismatch_marker(self):
        resp = self.get()
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Map predicted", html)
        self.assertIn("Cropland", html)
        self.assertIn("Built-up", html)
        self.assertIn('tag warn">Built-up', html)
        self.assertNotIn('tag warn">Cropland', html)
        self.assertIn("interpreters disagree", html)
        self.assertIn("agree in 2020", resp.context["cmp"]["summary"])
        self.assertIn("differ in 2024", resp.context["cmp"]["summary"])

    def test_initial_is_interpreter_class_not_map_class(self):
        with acting_as("system"):
            self.p.map_class_2020 = "water"
            self.p.save()
        self.assertEqual(self.get().context["form"].initial["final_class_2020"], "crop")

    def test_initial_blank_when_interpreters_disagree_or_unlabelled(self):
        initial = self.get().context["form"].initial
        self.assertEqual(initial["final_class_2024"], "")
        with acting_as("system"):
            Interpretation.objects.filter(point=self.p).delete()
        self.assertEqual(self.get().context["form"].initial["final_class_2020"], "")

    def test_initial_uses_saved_final_class_when_resolved(self):
        with acting_as("system"):
            self.p.final_class_2024 = "water"
            self.p.save()
        self.assertEqual(self.get().context["form"].initial["final_class_2024"], "water")

    def test_blank_final_class_is_rejected(self):
        resp = self.as_user("reviewer").post(reverse("portal:review_point", args=[self.p.pk]), {"final_class_2020": "", "final_class_2024": "built", "reason": "x"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("final_class_2020", resp.context["form"].errors)


class ReviewChipTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        with acting_as("system"):
            self.p = ReferencePoint.objects.create(sample_id="RC-1", geom=Point(74.25, 31.45, srid=4326), stratum="stable_crop", map_class_2020="crop", map_class_2024="crop")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.url = reverse("portal:review_chip", args=[self.p.pk])

    def test_reviewer_gets_existing_chip(self):
        (self.dir / f"{self.p.pk}.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        with override_settings(LABEL_CHIPS_DIR=self.dir):
            resp = self.as_user("reviewer").get(self.url)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp["Content-Type"], "image/png")
            resp.close()

    def test_missing_chip_is_404(self):
        with override_settings(LABEL_CHIPS_DIR=self.dir):
            self.assertEqual(self.as_user("reviewer").get(self.url).status_code, 404)

    def test_interpreter_and_viewer_forbidden(self):
        (self.dir / f"{self.p.pk}.png").write_bytes(b"x")
        with override_settings(LABEL_CHIPS_DIR=self.dir):
            for who in ("interp_w", "viewer"):
                self.assertEqual(self.as_user(who).get(self.url).status_code, 403, who)
