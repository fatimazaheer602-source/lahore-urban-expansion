"""Review list: filters, sorting and bulk approve."""
from django.contrib.gis.geos import Point
from django.urls import reverse
from django.utils import timezone

from accounts.actor import acting_as
from audit.models import AuditEvent
from geodata.models import Interpretation, ReferencePoint

from .base import ProjectTestCase


class ReviewListTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        w, e = self.users["interp_w"], self.users["interp_e"]
        with acting_as("system"):
            self.agree = self.point("R-AGREE", "stable_crop", "crop", "crop")
            self.clash = self.point("R-CLASH", "crop_to_built", "crop", "built")
            self.done = self.point("R-DONE", "stable_crop", "crop", "crop")
            self.half = self.point("R-HALF", "stable_crop", "crop", "crop")
            self.blank = self.point("R-BLANK", "stable_crop", "crop", "crop")
            self.label(self.agree, w, 2020, "crop", "high")
            self.label(self.agree, w, 2024, "built", "low")
            self.label(self.clash, w, 2020, "crop", "high")
            self.label(self.clash, w, 2024, "built", "high")
            self.label(self.clash, e, 2024, "bare", "medium")
            self.label(self.done, w, 2020, "crop", "high")
            self.label(self.done, w, 2024, "crop", "high")
            self.done.final_class_2020 = self.done.final_class_2024 = "crop"
            self.done.resolved_at = timezone.now()
            self.done.save()
            self.label(self.half, w, 2020, "crop", "high")

    def point(self, sid, stratum, m20, m24):
        return ReferencePoint.objects.create(sample_id=sid, geom=Point(74.25, 31.45, srid=4326), stratum=stratum, map_class_2020=m20, map_class_2024=m24)

    def label(self, point, user, year, cls, conf):
        Interpretation.objects.create(point=point, interpreter=user, year=year, reference_class=cls, imagery_source="wayback", confidence=conf)

    def ids(self, **params):
        resp = self.as_user("reviewer").get(reverse("portal:review_list"), params)
        self.assertEqual(resp.status_code, 200)
        return {r["point"].sample_id for r in resp.context["rows"]}

    def test_filter_by_status(self):
        self.assertEqual(self.ids(status="disagree"), {"R-CLASH"})
        self.assertEqual(self.ids(status="resolved"), {"R-DONE"})
        self.assertEqual(self.ids(status="none"), {"R-BLANK"})
        self.assertIn("R-AGREE", self.ids(status="agreed"))
        self.assertNotIn("R-DONE", self.ids(status="unresolved"))
        self.assertIn("R-CLASH", self.ids(status="unresolved"))

    def test_filter_by_confidence_and_matches(self):
        self.assertEqual(self.ids(confidence="low"), {"R-AGREE"})
        self.assertLessEqual({"R-AGREE", "R-CLASH"}, self.ids(confidence="medium_low"))
        self.assertNotIn("R-DONE", self.ids(confidence="medium_low"))
        self.assertIn("R-DONE", self.ids(confidence="high"))
        self.assertNotIn("R-AGREE", self.ids(confidence="high"))
        self.assertEqual(self.ids(matches="yes", stratum="stable_crop"), {"R-DONE"})
        self.assertIn("R-AGREE", self.ids(matches="no"))

    def test_sort_params_do_not_error(self):
        for key in ("sample", "stratum", "confidence", "interpreter", "status"):
            for sign in ("", "-"):
                self.ids(sort=sign + key)
        self.ids(sort="nonsense")
        resp = self.as_user("reviewer").get(reverse("portal:review_list"), {"sort": "-sample", "status": "agreed"})
        order = [r["point"].sample_id for r in resp.context["rows"]]
        self.assertEqual(order, sorted(order, reverse=True))

    def test_bulk_approve_sets_classes_and_audits(self):
        resp = self.as_user("reviewer").post(
            reverse("portal:review_bulk_approve"),
            {"points": [self.agree.pk], "reason": "looks right", "query": "status=agreed&sort=-sample"},
        )
        self.assertRedirects(resp, reverse("portal:review_list") + "?status=agreed&sort=-sample", fetch_redirect_response=False)
        self.agree.refresh_from_db()
        self.assertEqual((self.agree.final_class_2020, self.agree.final_class_2024), ("crop", "built"))
        self.assertEqual(self.agree.resolved_by, self.users["reviewer"])
        self.assertIsNotNone(self.agree.resolved_at)
        with acting_as("admin"):
            events = AuditEvent.objects.filter(action="point.resolve", target_id=str(self.agree.pk))
            self.assertEqual(events.count(), 1)
            self.assertEqual(events[0].reason, "looks right")

    def test_bulk_approve_skips_and_reports(self):
        resp = self.as_user("reviewer").post(
            reverse("portal:review_bulk_approve"),
            {"points": [self.clash.pk, self.done.pk, self.half.pk, self.blank.pk, self.agree.pk], "query": "https://evil.example/"},
            follow=True,
        )
        self.assertEqual(resp.redirect_chain[0][0].split("?")[0], reverse("portal:review_list"))
        text = " ".join(str(m) for m in resp.context["messages"])
        self.assertIn("Approved 1; skipped 4 (1 disagree, 1 already resolved, 2 missing a year)", text)
        for p in (self.clash, self.half, self.blank):
            p.refresh_from_db()
            self.assertIsNone(p.resolved_at)
        with acting_as("admin"):
            events = AuditEvent.objects.filter(action="point.resolve")
            self.assertEqual(events.count(), 1)
            self.assertEqual(events[0].reason, "Bulk approve: accepted interpreter labels")

    def test_bulk_approve_permissions(self):
        url = reverse("portal:review_bulk_approve")
        for who in ("interp_w", "viewer"):
            self.assertEqual(self.as_user(who).post(url, {"points": [self.agree.pk]}).status_code, 403, who)
        self.agree.refresh_from_db()
        self.assertIsNone(self.agree.resolved_at)
        self.assertEqual(self.as_user("reviewer").get(url).status_code, 405)
