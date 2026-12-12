"""Refuse conflicting legacy assignments before adding global uniqueness."""

from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def check_exclusive_assignments(apps, schema_editor):
    grants = apps.get_model("accounts", "LocationGrant")
    conflicts = (
        grants.objects.using(schema_editor.connection.alias)
        .filter(role="agent")
        .order_by()
        .values("user_id")
        .annotate(total=models.Count("pk"))
        .filter(total__gt=1)
    )
    if count := conflicts.count():
        raise RuntimeError(
            f"{count} accounts have multiple commercial assignments. "
            "Reconcile them with authorization before migrating."
        )


def guard_reassignment_downgrade(apps, schema_editor):
    users = apps.get_model("accounts", "User")
    if (
        users.objects.using(schema_editor.connection.alias)
        .filter(assignment_revision__gt=0)
        .exists()
    ):
        raise IrreversibleError("Downgrade would discard commercial reassignment revocations.")


class Migration(migrations.Migration):
    dependencies = [("accounts", "0015_staff_invitation")]
    operations = [
        migrations.RunPython(check_exclusive_assignments, migrations.RunPython.noop),
        migrations.AddField(
            model_name="user",
            name="assignment_revision",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddConstraint(
            model_name="locationgrant",
            constraint=models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(role="agent"),
                name="one_commercial_store_per_user",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_reassignment_downgrade),
    ]
