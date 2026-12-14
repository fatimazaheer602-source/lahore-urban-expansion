"""Row-level security: the database enforces the rules even when the application is bypassed."""
from django.db import DatabaseError, connection, transaction

from accounts.actor import acting_as, set_actor

from .base import ProjectTestCase


class RowLevelSecurityTests(ProjectTestCase):
    def run_sql(self, sql, params=None):
        with connection.cursor() as c:
            c.execute(sql, params or [])
            return c.rowcount

    def assertRefused(self, sql, params=None):
        with self.assertRaises(DatabaseError), transaction.atomic():
            self.run_sql(sql, params)

    def insert_label_sql(self):
        return (
            "INSERT INTO geodata_interpretation (point_id, interpreter_id, year, reference_class, imagery_source, confidence, comment, created_at, updated_at) "
            "VALUES (%s, %s, 2020, 'crop', 'wayback', 'high', '', now(), now())"
        )

    def test_interpreter_cannot_insert_outside_zone_even_with_raw_sql(self):
        user = self.users["interp_w"]
        set_actor(user)
        self.assertRefused(self.insert_label_sql(), [self.point_e.pk, user.pk])
        self.assertEqual(self.run_sql(self.insert_label_sql(), [self.point_w.pk, user.pk]), 1)

    def test_interpreter_cannot_write_as_someone_else(self):
        set_actor(self.users["interp_w"])
        self.assertRefused(self.insert_label_sql(), [self.point_w.pk, self.users["interp_e"].pk])

    def test_interpreter_cannot_touch_other_labels(self):
        set_actor(self.users["interp_w"])
        self.assertEqual(self.run_sql("UPDATE geodata_interpretation SET reference_class='water' WHERE id=%s", [self.label_e.pk]), 0)
        self.assertEqual(self.run_sql("DELETE FROM geodata_interpretation WHERE id=%s", [self.label_e.pk]), 0)

    def test_viewer_cannot_change_reference_points(self):
        set_actor(self.users["viewer"])
        self.assertEqual(self.run_sql("UPDATE geodata_referencepoint SET stratum='x' WHERE id=%s", [self.point_w.pk]), 0)

    def test_no_identity_means_no_writes(self):
        with connection.cursor() as c:
            c.execute("SELECT set_config('app.role', '', false), set_config('app.user_id', '', false)")
        self.assertRefused(
            "INSERT INTO geodata_changepatch (release_id, geom, from_class, to_class, epoch_from, epoch_to) "
            "VALUES (%s, ST_GeomFromText('MULTIPOLYGON(((74 31,74.01 31,74.01 31.01,74 31)))', 4326), 'crop', 'built', 2020, 2024)",
            [self.release.pk],
        )

    def test_audit_log_is_append_only_and_admin_readable(self):
        from audit.log import record

        set_actor(self.users["viewer"])
        record("test.event", actor=self.users["viewer"])  # anyone may append
        self.assertEqual(self.run_sql("SELECT 1 FROM audit_auditevent"), 0)  # but a viewer reads nothing
        with acting_as("admin"):
            self.assertGreater(self.run_sql("SELECT 1 FROM audit_auditevent"), 0)
            self.assertEqual(self.run_sql("UPDATE audit_auditevent SET reason='edited'"), 0)
            self.assertEqual(self.run_sql("DELETE FROM audit_auditevent"), 0)
            self.assertGreater(self.run_sql("SELECT 1 FROM audit_auditevent"), 0)
