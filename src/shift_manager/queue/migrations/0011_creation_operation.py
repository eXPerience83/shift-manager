from django.db import migrations, models


def preserve_creation_operations(apps, schema_editor):
    entries = apps.get_model("queue", "QueueEntry").objects.using(schema_editor.connection.alias)
    if entries.filter(creation_id__isnull=False).exists():
        raise RuntimeError("Cannot downgrade while recorded creation operations exist.")


class Migration(migrations.Migration):
    dependencies = [("queue", "0010_interaction_origin")]

    operations = [
        migrations.AddField(
            model_name="queueentry",
            name="creation_id",
            field=models.UUIDField(editable=False, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="queueentry",
            name="creation_request",
            field=models.CharField(blank=True, default="", editable=False, max_length=29),
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_creation_operations),
    ]
