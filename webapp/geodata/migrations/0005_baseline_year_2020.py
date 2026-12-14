"""The baseline year is 2020, not 2019 (spring-2019 Sentinel-2 was too cloudy for a composite comparable with 2021 and 2024).

Renames the 2019 class columns and moves existing 2019 rows to 2020. The row-level-security policies do not name these
columns, so they need no change. The data update runs as the 'system' role for this transaction only.
"""
from django.db import migrations, models

MOVE = """
SELECT set_config('app.role', 'system', true);
UPDATE geodata_interpretation SET year = 2020 WHERE year = 2019;
UPDATE geodata_changepatch SET epoch_from = 2020 WHERE epoch_from = 2019;
"""
BACK = MOVE.replace("year = 2020 WHERE year = 2019", "year = 2019 WHERE year = 2020").replace("epoch_from = 2020 WHERE epoch_from = 2019", "epoch_from = 2019 WHERE epoch_from = 2020")


class Migration(migrations.Migration):
    dependencies = [("geodata", "0004_row_level_security_new_tables")]

    operations = [
        migrations.RenameField("referencepoint", "map_class_2019", "map_class_2020"),
        migrations.RenameField("referencepoint", "final_class_2019", "final_class_2020"),
        migrations.AlterField("changepatch", "epoch_from", models.PositiveSmallIntegerField(default=2020)),
        migrations.AlterField("interpretation", "year", models.PositiveSmallIntegerField(choices=[(2020, "2020"), (2024, "2024")])),
        migrations.RunSQL(MOVE, BACK),
    ]
