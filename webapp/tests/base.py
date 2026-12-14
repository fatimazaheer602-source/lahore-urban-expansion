from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.cache import cache
from django.test import TestCase

from accounts.actor import acting_as
from accounts.models import TOTPDevice, User, WorkZone
from accounts.roles import assign_role
from geodata import spatial
from geodata.models import ChangePatch, DataRelease, Interpretation, ReferencePoint

PASSWORD = "a-long-test-passphrase-2026"
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
WEST = (74.15, 31.35, 74.325, 31.65)
EAST = (74.325, 31.35, 74.50, 31.65)


def square(lon, lat, half_deg=0.001):
    return MultiPolygon(Polygon.from_bbox((lon - half_deg, lat - half_deg, lon + half_deg, lat + half_deg)), srid=4326)


class ProjectTestCase(TestCase):
    """Two zones, one user per role, a few patches and reference points."""

    @classmethod
    def setUpTestData(cls):
        with acting_as("system"):
            cls.release = DataRelease.objects.create(name="test", is_demo=True)
            cls.west = WorkZone.objects.create(name="West", geom=MultiPolygon(Polygon.from_bbox(WEST), srid=4326))
            cls.east = WorkZone.objects.create(name="East", geom=MultiPolygon(Polygon.from_bbox(EAST), srid=4326))

            cls.users = {}
            for name, role, zone in [
                ("registered", "registered", None),
                ("viewer", "viewer", None),
                ("interp_w", "interpreter", cls.west),
                ("interp_e", "interpreter", cls.east),
                ("reviewer", "reviewer", None),
                ("admin", "admin", None),
            ]:
                user = User.objects.create_user(name, f"{name}@example.org", PASSWORD, work_zone=zone)
                assign_role(user, role)
                cls.users[name] = user
            # Reviewer and admin roles require a confirmed second factor.
            for name in ("reviewer", "admin"):
                TOTPDevice.objects.create(user=cls.users[name], secret=TOTP_SECRET, confirmed=True)

            cls.patch_w = ChangePatch.objects.create(release=cls.release, geom=square(74.25, 31.45), from_class="crop", to_class="built")
            cls.patch_e = ChangePatch.objects.create(release=cls.release, geom=square(74.40, 31.50), from_class="crop", to_class="built")
            cls.patch_e2 = ChangePatch.objects.create(release=cls.release, geom=square(74.42, 31.52), from_class="crop", to_class="bare")
            spatial.update_patch_areas(cls.release.pk)
            spatial.build_hotspots(cls.release.pk)

            cls.point_w = ReferencePoint.objects.create(
                sample_id="T-W1", geom=Point(74.25, 31.45, srid=4326), stratum="crop_to_built", map_class_2020="crop", map_class_2024="built"
            )
            cls.point_e = ReferencePoint.objects.create(
                sample_id="T-E1", geom=Point(74.40, 31.50, srid=4326), stratum="stable_crop", map_class_2020="crop", map_class_2024="crop"
            )
            cls.label_w = Interpretation.objects.create(
                point=cls.point_w, interpreter=cls.users["interp_w"], year=2024, reference_class="built", imagery_source="wayback"
            )
            cls.label_e = Interpretation.objects.create(
                point=cls.point_e, interpreter=cls.users["interp_e"], year=2024, reference_class="crop", imagery_source="wayback"
            )

    def setUp(self):
        cache.clear()  # reset rate-limit counters

    def as_user(self, name):
        self.client.force_login(self.users[name])
        return self.client

    def label_payload(self, year=2020, cls="crop", **extra):
        return {"year": year, "reference_class": cls, "imagery_source": "wayback", "confidence": "high", **extra}
