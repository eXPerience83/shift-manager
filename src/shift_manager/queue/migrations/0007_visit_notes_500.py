from django.db import migrations, models
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual


def reject_overlong_existing_notes(apps, schema_editor):
    details = apps.get_model("queue", "VisitDetails")
    count = (
        details.objects.using(schema_editor.connection.alias)
        .annotate(note_length=Length("notes"))
        .filter(note_length__gt=500)
        .count()
    )
    if count:
        raise RuntimeError(
            f"Cannot enforce the 500-character visit-note limit: {count} existing rows exceed it. "
            "No notes were changed; preserve and resolve these rows before retrying the migration."
        )


class Migration(migrations.Migration):
    dependencies = [("queue", "0006_visit_privacy")]

    operations = [
        migrations.RunPython(reject_overlong_existing_notes, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="visitdetails",
            name="notes",
            field=models.TextField(blank=True, max_length=500),
        ),
        migrations.AddConstraint(
            model_name="visitdetails",
            constraint=models.CheckConstraint(
                condition=LessThanOrEqual(Length("notes"), 500), name="visit_notes_max_500"
            ),
        ),
    ]
