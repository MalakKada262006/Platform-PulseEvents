from django.db import migrations


def migrate_event_tags_to_theme_names(apps, schema_editor):
    Theme = apps.get_model("events", "Theme")
    Event = apps.get_model("events", "Event")
    slug_to_name = {t.slug.strip().lower(): t.name.strip() for t in Theme.objects.all() if t.slug}

    for ev in Event.objects.all():
        seen = set()
        new_tags = []
        for raw in (ev.tags or "").split(","):
            tok = raw.strip()
            if not tok:
                continue
            mapped = slug_to_name.get(tok.lower(), tok)
            key = mapped.lower()
            if key not in seen:
                seen.add(key)
                new_tags.append(mapped)
        ev.tags = ",".join(new_tags or ["Technologie"])[:300]
        ev.save(update_fields=["tags"])


class Migration(migrations.Migration):

    dependencies = [
        ("events", "0003_event_description_event_image_url"),
    ]

    operations = [
        migrations.RenameField(
            model_name="event",
            old_name="groupname",
            new_name="organisateur",
        ),
        migrations.RunPython(migrate_event_tags_to_theme_names, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="theme",
            name="slug",
        ),
    ]
