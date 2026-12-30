import django.db.models.deletion
from django.db import migrations, models


def preserve_catalog(apps, schema_editor):
    carriers = apps.get_model("queue", "Carrier").objects.using(schema_editor.connection.alias)
    if carriers.exists():
        raise RuntimeError("Cannot downgrade while the carrier catalog contains records.")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0016_exclusive_commercial_grant"),
        ("queue", "0011_creation_operation"),
    ]

    operations = [
        migrations.CreateModel(
            name="Carrier",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=120, verbose_name="Name")),
                ("active", models.BooleanField(default=True, verbose_name="Active")),
                (
                    "organization",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="accounts.organization"
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["organization", "name"], name="unique_carrier_name"
                    )
                ],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_catalog),
    ]
