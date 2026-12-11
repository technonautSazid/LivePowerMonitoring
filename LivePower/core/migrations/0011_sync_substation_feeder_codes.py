from django.db import migrations


def sync_substation_and_feeder_codes(apps, schema_editor):
    database = schema_editor.connection.alias
    Substation = apps.get_model("core", "Substation")
    Feeder = apps.get_model("core", "Feeder")

    substations = list(
        Substation.objects.using(database)
        .select_related("area_office")
        .order_by("pk")
    )
    planned_substations = []
    for substation in substations:
        expected_code = f"{substation.area_office.code}-SS{substation.sequence:02d}"
        if substation.code != expected_code:
            planned_substations.append((substation, expected_code))

    for substation, _ in planned_substations:
        substation.code = f"__MIG_SS_{substation.pk}__"
        substation.save(using=database, update_fields=("code",))

    for substation, expected_code in planned_substations:
        substation.code = expected_code
        substation.save(using=database, update_fields=("code",))

    feeders = list(
        Feeder.objects.using(database)
        .select_related("substation")
        .order_by("pk")
    )
    planned_feeders = []
    for feeder in feeders:
        expected_code = f"{feeder.substation.code}-F{feeder.sequence:02d}"
        if feeder.code != expected_code:
            planned_feeders.append((feeder, expected_code))

    for feeder, _ in planned_feeders:
        feeder.code = f"__MIG_FD_{feeder.pk}__"
        feeder.save(using=database, update_fields=("code",))

    for feeder, expected_code in planned_feeders:
        feeder.code = expected_code
        feeder.save(using=database, update_fields=("code",))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0010_headquarters_area_office_code_sequences"),
    ]

    operations = [
        migrations.RunPython(
            sync_substation_and_feeder_codes,
            migrations.RunPython.noop,
        ),
    ]
