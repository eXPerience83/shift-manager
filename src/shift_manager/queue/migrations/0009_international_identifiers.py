from django.db import migrations, models


def keep_international_documents(apps, schema_editor):
    details = apps.get_model("queue", "VisitDetails").objects.using(schema_editor.connection.alias)
    if details.filter(document_type__in=["passport", "foreign_id", "other"]).exists():
        raise RuntimeError(
            "Cannot downgrade while visits use international document types. "
            "Preserve the records and restore a compatible schema instead."
        )


class Migration(migrations.Migration):
    dependencies = [("queue", "0008_single_active_agent")]

    operations = [
        migrations.AlterField(
            model_name="visitdetails",
            name="document_type",
            field=models.CharField(
                blank=True,
                choices=[
                    ("dni", "Spanish DNI"),
                    ("nie", "NIE"),
                    ("cif", "Spanish company NIF/CIF"),
                    ("passport", "Passport"),
                    ("foreign_id", "Foreign national identity document"),
                    ("other", "Other identity document"),
                ],
                max_length=10,
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, keep_international_documents),
    ]
