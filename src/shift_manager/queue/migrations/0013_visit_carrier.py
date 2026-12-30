import django.core.validators
from django.db import migrations, models


def preserve_snapshots(apps, schema_editor):
    details = apps.get_model("queue", "VisitDetails").objects.using(schema_editor.connection.alias)
    if details.exclude(carrier="").exists():
        raise RuntimeError("Cannot downgrade while recorded carrier snapshots exist.")


class Migration(migrations.Migration):
    dependencies = [("queue", "0012_carrier")]

    operations = [
        migrations.AddField(
            model_name="visitdetails",
            name="carrier",
            field=models.CharField(
                max_length=125,
                blank=True,
                validators=[
                    django.core.validators.RegexValidator(r"\A(?:unknown|other|name:.{1,120})\Z")
                ],
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_snapshots),
    ]
