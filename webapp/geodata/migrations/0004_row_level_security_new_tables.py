"""Row-level security for the admin-unit and validation-block tables: read for all, write by batch loads."""
from django.db import migrations

FORWARD = r"""
ALTER TABLE geodata_adminunit ENABLE ROW LEVEL SECURITY;
ALTER TABLE geodata_adminunit FORCE ROW LEVEL SECURITY;
CREATE POLICY unit_read ON geodata_adminunit FOR SELECT USING (true);
CREATE POLICY unit_write ON geodata_adminunit FOR ALL
  USING (app_role() IN ('admin', 'system')) WITH CHECK (app_role() IN ('admin', 'system'));

ALTER TABLE geodata_validationblock ENABLE ROW LEVEL SECURITY;
ALTER TABLE geodata_validationblock FORCE ROW LEVEL SECURITY;
CREATE POLICY block_read ON geodata_validationblock FOR SELECT USING (true);
CREATE POLICY block_write ON geodata_validationblock FOR ALL
  USING (app_role() IN ('admin', 'system')) WITH CHECK (app_role() IN ('admin', 'system'));
"""

BACKWARD = r"""
DROP POLICY IF EXISTS unit_read ON geodata_adminunit;
DROP POLICY IF EXISTS unit_write ON geodata_adminunit;
ALTER TABLE geodata_adminunit DISABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS block_read ON geodata_validationblock;
DROP POLICY IF EXISTS block_write ON geodata_validationblock;
ALTER TABLE geodata_validationblock DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("geodata", "0003_adminunit_validationblock")]
    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
