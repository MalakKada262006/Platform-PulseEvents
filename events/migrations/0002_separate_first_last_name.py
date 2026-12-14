from django.db import migrations, models


def split_full_name(apps, schema_editor):
    User = apps.get_model("events", "User")
    for user in User.objects.all():
        parts = (user.full_name or "").strip().split(None, 1)
        user.first_name = parts[0][:80] if parts else "Utilisateur"
        user.last_name = parts[1][:80] if len(parts) > 1 else ""
        user.save(update_fields=["first_name", "last_name"])


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="first_name",
            field=models.CharField(default="", max_length=80),
        ),
        migrations.AddField(
            model_name="user",
            name="last_name",
            field=models.CharField(blank=True, default="", max_length=80),
        ),
        migrations.RunPython(split_full_name, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="user",
            name="full_name",
        ),
        migrations.AlterField(
            model_name="user",
            name="first_name",
            field=models.CharField(max_length=80),
        ),
    ]
