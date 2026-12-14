"""Row-level security: the database enforces the access rules too (defence in depth).

Django connects as one role (lulc_app), so each request first sets app.user_id and
app.role (accounts/middleware.py). These policies read those settings. FORCE makes the
rules apply even to the table owner. Only superusers and BYPASSRLS roles skip them,
which is why the app must never connect as a superuser.

Roles: anonymous, registered, viewer, interpreter, reviewer, admin, and 'system' for
trusted batch jobs (management commands).
"""
from django.db import migrations

FORWARD = r"""
CREATE OR REPLACE FUNCTION app_user_id() RETURNS bigint LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.user_id', true), '')::bigint $$;

CREATE OR REPLACE FUNCTION app_role() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT COALESCE(NULLIF(current_setting('app.role', true), ''), 'anonymous') $$;

-- Spatial rule: is this point inside the work zone of the current user?
CREATE OR REPLACE FUNCTION app_point_in_my_zone(p_point_id bigint) RETURNS boolean LANGUAGE sql STABLE AS
$$
  SELECT EXISTS (
    SELECT 1
    FROM geodata_referencepoint p
    JOIN accounts_user u ON u.id = app_user_id()
    JOIN accounts_workzone z ON z.id = u.work_zone_id
    WHERE p.id = p_point_id AND ST_Within(p.geom, z.geom)
  )
$$;

-- Reference points: everyone the app lets through may read; only reviewers and admins write.
ALTER TABLE geodata_referencepoint ENABLE ROW LEVEL SECURITY;
ALTER TABLE geodata_referencepoint FORCE ROW LEVEL SECURITY;
CREATE POLICY rp_read ON geodata_referencepoint FOR SELECT USING (true);
CREATE POLICY rp_insert ON geodata_referencepoint FOR INSERT
  WITH CHECK (app_role() IN ('reviewer', 'admin', 'system'));
CREATE POLICY rp_update ON geodata_referencepoint FOR UPDATE
  USING (app_role() IN ('reviewer', 'admin', 'system'))
  WITH CHECK (app_role() IN ('reviewer', 'admin', 'system'));
CREATE POLICY rp_delete ON geodata_referencepoint FOR DELETE
  USING (app_role() IN ('reviewer', 'admin', 'system'));

-- Interpretations: role + ownership + spatial rule.
ALTER TABLE geodata_interpretation ENABLE ROW LEVEL SECURITY;
ALTER TABLE geodata_interpretation FORCE ROW LEVEL SECURITY;
CREATE POLICY lab_read ON geodata_interpretation FOR SELECT USING (true);
CREATE POLICY lab_insert ON geodata_interpretation FOR INSERT WITH CHECK (
  app_role() IN ('reviewer', 'admin', 'system')
  OR (app_role() = 'interpreter' AND interpreter_id = app_user_id() AND app_point_in_my_zone(point_id))
);
CREATE POLICY lab_update ON geodata_interpretation FOR UPDATE
  USING (app_role() IN ('reviewer', 'admin', 'system') OR (app_role() = 'interpreter' AND interpreter_id = app_user_id()))
  WITH CHECK (
    app_role() IN ('reviewer', 'admin', 'system')
    OR (app_role() = 'interpreter' AND interpreter_id = app_user_id() AND app_point_in_my_zone(point_id))
  );
CREATE POLICY lab_delete ON geodata_interpretation FOR DELETE
  USING (app_role() IN ('reviewer', 'admin', 'system') OR (app_role() = 'interpreter' AND interpreter_id = app_user_id()));

-- Change patches and hotspot cells: written only by batch loads.
ALTER TABLE geodata_changepatch ENABLE ROW LEVEL SECURITY;
ALTER TABLE geodata_changepatch FORCE ROW LEVEL SECURITY;
CREATE POLICY patch_read ON geodata_changepatch FOR SELECT USING (true);
CREATE POLICY patch_write ON geodata_changepatch FOR ALL
  USING (app_role() IN ('admin', 'system')) WITH CHECK (app_role() IN ('admin', 'system'));

ALTER TABLE geodata_hotspotcell ENABLE ROW LEVEL SECURITY;
ALTER TABLE geodata_hotspotcell FORCE ROW LEVEL SECURITY;
CREATE POLICY cell_read ON geodata_hotspotcell FOR SELECT USING (true);
CREATE POLICY cell_write ON geodata_hotspotcell FOR ALL
  USING (app_role() IN ('admin', 'system')) WITH CHECK (app_role() IN ('admin', 'system'));

-- Audit log: append-only. Anyone the app acts for may add a row; only admins read;
-- there is no UPDATE or DELETE policy, so nobody subject to RLS can alter history.
ALTER TABLE audit_auditevent ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_auditevent FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_append ON audit_auditevent FOR INSERT WITH CHECK (true);
CREATE POLICY audit_read ON audit_auditevent FOR SELECT USING (app_role() IN ('admin', 'system'));

-- Least privilege for GeoServer: read-only, and only the two layers it publishes.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'geoserver_ro') THEN
    GRANT SELECT ON geodata_changepatch, geodata_hotspotcell TO geoserver_ro;
  END IF;
END $$;
"""

BACKWARD = r"""
DROP POLICY IF EXISTS rp_read ON geodata_referencepoint;
DROP POLICY IF EXISTS rp_insert ON geodata_referencepoint;
DROP POLICY IF EXISTS rp_update ON geodata_referencepoint;
DROP POLICY IF EXISTS rp_delete ON geodata_referencepoint;
ALTER TABLE geodata_referencepoint DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lab_read ON geodata_interpretation;
DROP POLICY IF EXISTS lab_insert ON geodata_interpretation;
DROP POLICY IF EXISTS lab_update ON geodata_interpretation;
DROP POLICY IF EXISTS lab_delete ON geodata_interpretation;
ALTER TABLE geodata_interpretation DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS patch_read ON geodata_changepatch;
DROP POLICY IF EXISTS patch_write ON geodata_changepatch;
ALTER TABLE geodata_changepatch DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS cell_read ON geodata_hotspotcell;
DROP POLICY IF EXISTS cell_write ON geodata_hotspotcell;
ALTER TABLE geodata_hotspotcell DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS audit_append ON audit_auditevent;
DROP POLICY IF EXISTS audit_read ON audit_auditevent;
ALTER TABLE audit_auditevent DISABLE ROW LEVEL SECURITY;
DROP FUNCTION IF EXISTS app_point_in_my_zone(bigint);
DROP FUNCTION IF EXISTS app_role();
DROP FUNCTION IF EXISTS app_user_id();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("geodata", "0001_initial"),
        ("accounts", "0001_initial"),
        ("audit", "0001_initial"),
    ]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
