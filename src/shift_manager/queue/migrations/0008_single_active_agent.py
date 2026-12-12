from django.db import migrations, models
from django.db.models import Count


def reject_conflicting_active_visits(apps, schema_editor):
    interactions = apps.get_model("queue", "Interaction")
    conflicts = (
        interactions.objects.using(schema_editor.connection.alias)
        .filter(ended_at__isnull=True)
        .values("agent_id")
        .annotate(active_count=Count("pk"))
        .filter(active_count__gt=1)
        .count()
    )
    if conflicts:
        raise RuntimeError(
            f"Cannot enforce one active visit per agent: {conflicts} conflicting agent identities. "
            "No visits were changed; resolve the active visits explicitly before retrying."
        )


class Migration(migrations.Migration):
    dependencies = [("queue", "0007_visit_notes_500")]

    operations = [
        migrations.RunPython(reject_conflicting_active_visits, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="interaction",
            constraint=models.UniqueConstraint(
                fields=["agent"],
                condition=models.Q(ended_at__isnull=True),
                name="one_active_interaction_per_agent",
            ),
        ),
    ]
