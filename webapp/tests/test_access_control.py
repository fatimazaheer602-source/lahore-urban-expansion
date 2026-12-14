"""Authorization: RBAC, ownership, spatial rules, blind labelling, broken access control, gateway."""
from unittest import mock

from django.urls import reverse

from accounts.actor import acting_as
from audit.models import AuditEvent
from geodata.models import Interpretation

from .base import ProjectTestCase


class RoleMatrixTests(ProjectTestCase):
    def status(self, who, method, url, data=None):
        client = self.client_class()
        if who != "anonymous":
            client.force_login(self.users[who])
        return getattr(client, method)(url, data or {}, content_type="application/json").status_code

    def test_reading_change_patches(self):
        url = reverse("api:patches")
        expected = {"anonymous": 401, "registered": 403, "viewer": 200, "interp_w": 200, "reviewer": 200, "admin": 200}
        for who, code in expected.items():
            self.assertEqual(self.status(who, "get", url), code, who)

    def test_public_layer_is_open_to_all(self):
        self.assertEqual(self.status("anonymous", "get", reverse("api:hotspots")), 200)

    def test_only_reviewers_add_reference_points(self):
        url = reverse("api:points")
        body = {"sample_id": "NEW-1", "lon": 74.3, "lat": 31.5, "stratum": "other"}
        self.assertEqual(self.status("viewer", "post", url, body), 403)
        self.assertEqual(self.status("interp_w", "post", url, body), 403)
        self.assertEqual(self.status("reviewer", "post", url, body), 201)

    def test_audit_is_admin_only(self):
        for who in ("viewer", "interp_w", "reviewer"):
            self.assertEqual(self.status(who, "get", reverse("api:audit")), 403, who)
        self.assertEqual(self.status("admin", "get", reverse("api:audit")), 200)

    def test_hidden_link_is_not_the_control(self):
        # The nav hides 'Review' from interpreters, but the server must refuse the URL too.
        self.assertEqual(self.status("interp_w", "get", reverse("portal:review_list")), 403)


class OwnershipAndIdorTests(ProjectTestCase):
    def test_changing_the_id_does_not_reach_someone_elses_label(self):
        client = self.as_user("interp_w")
        other = reverse("api:label", args=[self.label_e.pk])
        self.assertEqual(client.get(other).status_code, 404)
        self.assertEqual(client.put(other, self.label_payload(2024, "built"), content_type="application/json").status_code, 404)
        self.assertEqual(client.delete(other).status_code, 404)
        self.assertEqual(Interpretation.objects.get(pk=self.label_e.pk).reference_class, "crop")

    def test_owner_can_edit_own_label(self):
        client = self.as_user("interp_w")
        resp = client.put(reverse("api:label", args=[self.label_w.pk]), self.label_payload(2024, "bare"), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Interpretation.objects.get(pk=self.label_w.pk).reference_class, "bare")

    def test_reviewer_must_give_a_reason_to_change_someone_elses_label(self):
        client = self.as_user("reviewer")
        url = reverse("api:label", args=[self.label_w.pk])
        self.assertEqual(client.put(url, self.label_payload(2024, "veg"), content_type="application/json").status_code, 400)
        resp = client.put(url, self.label_payload(2024, "veg", reason="Wayback 2024 shows a park"), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        with acting_as("admin"):
            event = AuditEvent.objects.filter(action="label.update").latest("timestamp")
        self.assertEqual(event.reason, "Wayback 2024 shows a park")
        self.assertEqual(event.before["reference_class"], "built")
        self.assertEqual(event.after["reference_class"], "veg")

    def test_labels_lock_once_the_point_is_resolved(self):
        from django.utils import timezone

        with acting_as("system"):
            self.point_w.resolved_at = timezone.now()
            self.point_w.save()
        client = self.as_user("interp_w")
        resp = client.put(reverse("api:label", args=[self.label_w.pk]), self.label_payload(2024, "bare"), content_type="application/json")
        self.assertEqual(resp.status_code, 403)


class SpatialRuleTests(ProjectTestCase):
    def test_interpreter_labels_only_inside_her_zone(self):
        client = self.as_user("interp_w")
        inside = client.post(reverse("api:point-labels", args=[self.point_w.pk]), self.label_payload(2020), content_type="application/json")
        self.assertEqual(inside.status_code, 201)
        outside = client.post(reverse("api:point-labels", args=[self.point_e.pk]), self.label_payload(2020), content_type="application/json")
        self.assertEqual(outside.status_code, 404)

    def test_rights_move_with_the_zone(self):
        user = self.users["interp_w"]
        user.work_zone = self.east
        user.save()
        client = self.as_user("interp_w")
        resp = client.post(reverse("api:point-labels", args=[self.point_e.pk]), self.label_payload(2020), content_type="application/json")
        self.assertEqual(resp.status_code, 201)

    def test_interpreter_lists_only_her_zone(self):
        ids = {p["id"] for p in self.as_user("interp_w").get(reverse("api:points")).json()}
        self.assertEqual(ids, {self.point_w.pk})


class BlindLabellingAndPrecisionTests(ProjectTestCase):
    def test_map_class_hidden_until_labelled(self):
        client = self.as_user("interp_e")
        with acting_as("system"):
            Interpretation.objects.filter(point=self.point_e).delete()
        before = client.get(reverse("api:point", args=[self.point_e.pk])).json()
        self.assertNotIn("map_class_2024", before)
        client.post(reverse("api:point-labels", args=[self.point_e.pk]), self.label_payload(2024), content_type="application/json")
        after = client.get(reverse("api:point", args=[self.point_e.pk])).json()
        self.assertEqual(after["map_class_2024"], "crop")

    def test_interpreters_do_not_see_each_others_labels(self):
        with acting_as("system"):
            Interpretation.objects.create(point=self.point_w, interpreter=self.users["reviewer"], year=2024, reference_class="bare", imagery_source="gep")
        mine = self.as_user("interp_w").get(reverse("api:point-labels", args=[self.point_w.pk])).json()
        self.assertEqual({row["interpreter"] for row in mine}, {"interp_w"})
        everyone = self.as_user("reviewer").get(reverse("api:point-labels", args=[self.point_w.pk])).json()
        self.assertEqual({row["interpreter"] for row in everyone}, {"interp_w", "reviewer"})

    def test_viewers_get_rounded_coordinates(self):
        viewer = self.as_user("viewer").get(reverse("api:point", args=[self.point_w.pk])).json()
        self.assertEqual((viewer["lon"], viewer["lat"]), (74.25, 31.45))
        with acting_as("system"):
            self.point_w.geom.x, self.point_w.geom.y = 74.251234, 31.451234
            self.point_w.save()
        viewer = self.as_user("viewer").get(reverse("api:point", args=[self.point_w.pk])).json()
        self.assertEqual((viewer["lon"], viewer["lat"]), (74.251, 31.451))
        reviewer = self.as_user("reviewer").get(reverse("api:point", args=[self.point_w.pk])).json()
        self.assertEqual((reviewer["lon"], reviewer["lat"]), (74.251234, 31.451234))


class OgcGatewayTests(ProjectTestCase):
    def fake_upstream(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = b"PNGDATA"
        resp.headers = {"Content-Type": "image/png"}
        resp.status = 200
        return mock.patch("geodata.ogc.urllib.request.urlopen", return_value=resp)

    def getmap(self, layer):
        return reverse("ogc", args=["wms"]) + f"?service=WMS&request=GetMap&layers={layer}&bbox=74,31,75,32&width=10&height=10&srs=EPSG:4326&format=image/png"

    def test_public_layer_passes_through(self):
        with self.fake_upstream() as up:
            resp = self.client.get(self.getmap("lahore:hotspot_cells"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"PNGDATA")
        self.assertIn("/lahore/wms?", up.call_args[0][0].full_url)

    def test_protected_layer_needs_a_role(self):
        with self.fake_upstream():
            self.assertEqual(self.client.get(self.getmap("lahore:class_2024")).status_code, 403)
            self.assertEqual(self.as_user("viewer").get(self.getmap("lahore:class_2024")).status_code, 200)

    def test_unknown_layer_and_transactions_are_refused(self):
        client = self.as_user("admin")
        self.assertEqual(client.get(self.getmap("lahore:geodata_referencepoint")).status_code, 403)
        url = reverse("ogc", args=["wfs"]) + "?service=WFS&request=Transaction&typeNames=lahore:change_patches"
        self.assertEqual(client.get(url).status_code, 403)
        self.assertEqual(client.post(reverse("ogc", args=["wfs"])).status_code, 405)
