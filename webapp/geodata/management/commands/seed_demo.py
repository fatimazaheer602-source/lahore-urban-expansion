"""Load SYNTHETIC demo data so the app can be shown before the pipeline has produced results.

Every page shows a 'demo data' banner while this release is the latest one.
Nothing here is a finding about Lahore.
"""
import math
import random

from django.conf import settings
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.actor import acting_as
from accounts.models import User, WorkZone
from accounts.roles import assign_role
from geodata import demo_ml, spatial
from geodata.models import AdminUnit, ChangePatch, DataRelease, ReferencePoint, ValidationBlock

AOI = (74.15, 31.35, 74.50, 31.65)
MID_LON = (AOI[0] + AOI[2]) / 2
# Rough growth fronts for a believable picture (synthetic): south, south-east, east.
FRONTS = [(74.30, 31.40, 0.035), (74.43, 31.43, 0.03), (74.45, 31.55, 0.03), (74.22, 31.47, 0.025)]
TRANSITIONS = [(("crop", "built"), 0.62), (("crop", "bare"), 0.14), (("veg", "built"), 0.1), (("bare", "built"), 0.09), (("crop", "veg"), 0.05)]

DEMO_USERS = [
    ("admin_demo", "admin", None),
    ("reviewer_demo", "reviewer", None),
    ("interp_west", "interpreter", "West zone"),
    ("interp_east", "interpreter", "East zone"),
    ("viewer_demo", "viewer", None),
    ("newcomer_demo", "registered", None),
]


def box(x0, y0, x1, y1):
    return MultiPolygon(Polygon.from_bbox((x0, y0, x1, y1)), srid=4326)


class Command(BaseCommand):
    help = "Create synthetic demo zones, change patches, hotspot grid, reference points and (optionally) users."

    def add_arguments(self, parser):
        parser.add_argument("--patches", type=int, default=400)
        parser.add_argument("--points", type=int, default=80)
        parser.add_argument("--users", action="store_true", help="Also create one demo account per role.")
        parser.add_argument("--password", default="", help="Password for the demo accounts (at least 12 characters).")
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument(
            "--metrics",
            action="store_true",
            help="Also write a SYNTHETIC metrics.json to RESULTS_DIR (never over a real one).",
        )

    @transaction.atomic
    def handle(self, *args, **opts):
        rng = random.Random(opts["seed"])
        with acting_as("system"):
            DataRelease.objects.filter(is_demo=True).delete()
            release = DataRelease.objects.create(name="Synthetic demo", is_demo=True, notes="Random shapes for testing the app. Not real results.")

            west, _ = WorkZone.objects.update_or_create(name="West zone", defaults={"geom": box(AOI[0], AOI[1], MID_LON, AOI[3])})
            east, _ = WorkZone.objects.update_or_create(name="East zone", defaults={"geom": box(MID_LON, AOI[1], AOI[2], AOI[3])})

            patches = [self._patch(rng, release) for _ in range(opts["patches"])]
            ChangePatch.objects.bulk_create(patches)
            spatial.update_patch_areas(release.pk)
            cells = spatial.build_hotspots(release.pk)

            ReferencePoint.objects.filter(sample_id__startswith="DEMO-").delete()
            built = list(ChangePatch.objects.filter(release=release, from_class="crop", to_class="built"))
            points = []
            for n in range(opts["points"]):
                if n % 2 == 0 and built:
                    p = rng.choice(built)
                    pt = p.geom.point_on_surface
                    stratum, c19, c24 = "crop_to_built", "crop", "built"
                else:
                    pt = Point(rng.uniform(AOI[0], AOI[2]), rng.uniform(AOI[1], AOI[3]), srid=4326)
                    stratum, c19, c24 = rng.choice([("stable_crop", "crop", "crop"), ("stable_built", "built", "built"), ("other", "veg", "veg")])
                points.append(ReferencePoint(release=release, sample_id=f"DEMO-{n + 1:04d}", geom=pt, stratum=stratum, map_class_2020=c19, map_class_2024=c24))
            ReferencePoint.objects.bulk_create(points)

            # Synthetic admin units: a 4 x 3 grid, clearly named as demo, replaced by load_admin_units.
            AdminUnit.objects.filter(is_demo=True).delete()
            cols, rows = 4, 3
            dx, dy = (AOI[2] - AOI[0]) / cols, (AOI[3] - AOI[1]) / rows
            AdminUnit.objects.bulk_create(
                AdminUnit(
                    name=f"Demo unit {chr(65 + r)}{c + 1}",
                    level="DEMO",
                    source="seed_demo",
                    is_demo=True,
                    geom=box(AOI[0] + c * dx, AOI[1] + r * dy, AOI[0] + (c + 1) * dx, AOI[1] + (r + 1) * dy),
                )
                for r in range(rows)
                for c in range(cols)
            )

            # Synthetic spatial cross-validation blocks.
            blocks = demo_ml.demo_blocks(rng, AOI, FRONTS, settings.METRIC_SRID)
            ValidationBlock.objects.bulk_create(ValidationBlock(release=release, **b) for b in blocks)

        self.stdout.write(self.style.SUCCESS(f"Demo release: {len(patches)} patches, {cells} hotspot cells, {len(points)} reference points, zones West and East."))
        self.stdout.write(f"Demo admin units: {AdminUnit.objects.filter(is_demo=True).count()}; validation blocks: {len(blocks)}.")
        if opts["metrics"]:
            self._metrics(rng)
        if opts["users"]:
            self._users(opts["password"], west, east)

    def _metrics(self, rng):
        import json

        path = settings.RESULTS_DIR / "metrics.json"
        if path.exists() and not json.loads(path.read_text()).get("demo"):
            self.stdout.write(self.style.WARNING(f"{path} holds real results; not overwritten."))
            return
        demo_ml.write_metrics(path, rng)
        self.stdout.write(self.style.WARNING(f"Wrote SYNTHETIC {path}. Delete it before showing real results."))

    def _patch(self, rng, release):
        cx, cy, spread = rng.choice(FRONTS)
        lon = min(max(rng.gauss(cx, spread), AOI[0] + 0.005), AOI[2] - 0.005)
        lat = min(max(rng.gauss(cy, spread), AOI[1] + 0.005), AOI[3] - 0.005)
        centre = Point(lon, lat, srid=4326)
        centre.transform(settings.METRIC_SRID)
        w, h = rng.uniform(40, 350), rng.uniform(40, 350)
        angle = rng.uniform(0, math.pi)
        corners = []
        for dx, dy in ((-w, -h), (w, -h), (w, h), (-w, h), (-w, -h)):
            x = dx / 2 * math.cos(angle) - dy / 2 * math.sin(angle)
            y = dx / 2 * math.sin(angle) + dy / 2 * math.cos(angle)
            corners.append((centre.x + x, centre.y + y))
        poly = Polygon(corners, srid=settings.METRIC_SRID)
        poly.transform(4326)
        (frm, to), = rng.choices([t for t, _ in TRANSITIONS], weights=[w for _, w in TRANSITIONS])
        return ChangePatch(release=release, geom=MultiPolygon(poly, srid=4326), from_class=frm, to_class=to, mean_confidence=round(rng.uniform(0.6, 0.97), 3))

    def _users(self, password, west, east):
        if not settings.DEBUG:
            raise CommandError("Demo accounts are only created when DJANGO_DEBUG=1.")
        if len(password) < 12:
            raise CommandError("Give --password with at least 12 characters for the demo accounts.")
        zones = {"West zone": west, "East zone": east}
        for username, role, zone in DEMO_USERS:
            user, created = User.objects.get_or_create(username=username, defaults={"email": f"{username}@example.org"})
            user.set_password(password)
            user.work_zone = zones.get(zone)
            user.save()
            assign_role(user, role)
            self.stdout.write(f"  {username:<15} role={role:<12} zone={zone or '-'}")
        self.stdout.write(self.style.WARNING("Reviewer and admin accounts must enrol two-factor authentication at first sign-in."))
