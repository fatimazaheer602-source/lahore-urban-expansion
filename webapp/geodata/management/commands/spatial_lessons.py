"""Print the spatial-database lecture points, run against this project's own tables.

python manage.py spatial_lessons
"""
from django.core.management.base import BaseCommand
from django.db import connection, transaction


class _Rollback(Exception):
    pass

from accounts.actor import acting_as


class Command(BaseCommand):
    help = "Demonstrate SRID-correct area, the GiST index, ST_AsGeoJSON, a spatial join and row-level security."

    def handle(self, *args, **opts):
        with acting_as("system"), connection.cursor() as c:
            self.section("1. Measuring needs the right coordinate system")
            c.execute(
                """SELECT name, ST_Area(geom) AS wrong_sq_degrees,
                          ST_Area(ST_Transform(geom, 32643)) / 1e6 AS right_km2
                   FROM accounts_workzone ORDER BY name"""
            )
            for name, wrong, right in c.fetchall():
                self.stdout.write(f"  {name:<12} ST_Area(geom) = {wrong:.6f}  (square degrees: a number, not an area)")
                self.stdout.write(f"  {'':<12} ST_Area(ST_Transform(geom, 32643)) = {right:,.1f} km²")

            self.section("2. The GiST index: Index Scan vs Seq Scan")
            c.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'geodata_changepatch' AND indexdef ILIKE '%gist%'")
            self.stdout.write(f"  Spatial index on change patches: {[r[0] for r in c.fetchall()]}")
            c.execute("ANALYZE geodata_changepatch")
            c.execute("SET enable_seqscan = off")  # small demo tables: make the planner show the index path
            c.execute(
                """EXPLAIN ANALYZE SELECT id FROM geodata_changepatch
                   WHERE geom && ST_MakeEnvelope(74.28, 31.38, 74.32, 31.42, 4326)"""
            )
            for (line,) in c.fetchall():
                self.stdout.write("  " + line)
            c.execute("RESET enable_seqscan")

            self.section("3. A spatial join: no shared key, location is the join")
            c.execute(
                """SELECT z.name, COUNT(p.id), ROUND((SUM(ST_Area(ST_Transform(ST_Intersection(p.geom, z.geom), 32643))) / 1e4)::numeric, 1)
                   FROM accounts_workzone z JOIN geodata_changepatch p ON ST_Intersects(z.geom, p.geom)
                   WHERE p.from_class = 'crop' AND p.to_class = 'built'
                   GROUP BY z.name ORDER BY 3 DESC"""
            )
            for name, n, ha in c.fetchall():
                self.stdout.write(f"  {name:<12} {n:>4} patches, {ha} ha cropland → built-up")

            self.section("4. Sending it to the browser: ST_AsGeoJSON")
            c.execute("SELECT ST_AsGeoJSON(geom, 6) FROM geodata_changepatch ORDER BY area_m2 DESC LIMIT 1")
            row = c.fetchone()
            self.stdout.write("  " + (row[0][:160] + "…" if row else "(no patches loaded)"))

            self.section("5. Row-level security: the database refuses even if the app would not")
            c.execute("SELECT id FROM geodata_referencepoint ORDER BY id LIMIT 1")
            point = c.fetchone()
            if point:
                try:
                    with transaction.atomic():
                        c.execute("SELECT set_config('app.role', 'viewer', true)")
                        c.execute("UPDATE geodata_referencepoint SET stratum = 'tampered' WHERE id = %s", [point[0]])
                        self.stdout.write(f"  As 'viewer': UPDATE changed {c.rowcount} rows. The policy filters the row out of reach.")
                        raise _Rollback
                except _Rollback:
                    pass

    def section(self, title):
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(title))
