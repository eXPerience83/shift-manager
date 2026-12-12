from django.db import migrations, models


def preserve_recorded_origins(apps, schema_editor):
    interactions = apps.get_model("queue", "Interaction").objects.using(
        schema_editor.connection.alias
    )
    if interactions.exclude(origin="").exists():
        raise RuntimeError(
            "Cannot downgrade while recorded interaction origins exist. "
            "Preserve the records and restore a compatible schema instead."
        )


class Migration(migrations.Migration):
    dependencies = [("queue", "0009_international_identifiers")]

    operations = [
        migrations.AddField(
            model_name="interaction",
            name="origin",
            field=models.CharField(
                blank=True,
                choices=[
                    ("fifo", "FIFO call"),
                    ("manual_first", "Manual call of first waiting ticket"),
                    ("manual_later", "Manual call of a later ticket"),
                    ("walk_in_empty", "Walk-in with an empty queue"),
                    ("walk_in_waiting", "Walk-in with tickets waiting"),
                    ("transfer", "Transfer"),
                ],
                max_length=15,
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_recorded_origins),
    ]
