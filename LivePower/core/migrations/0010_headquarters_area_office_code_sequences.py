import re

from django.db import migrations, models


def _fallback_area_office_prefix(name):
    words = re.findall(r"[A-Za-z0-9]+", name or "")
    if len(words) >= 2:
        prefix = "".join(word[0] for word in words[:2])
    elif words:
        prefix = words[0][:2]
    else:
        prefix = "AO"
    return prefix.upper()


def _extract_area_office_base_prefix(office_code, org_code, office_name):
    if office_code:
        stripped = re.sub(r"\d+$", "", office_code)
        if stripped:
            return stripped
    return f"{org_code}-{_fallback_area_office_prefix(office_name)}"


def migrate_headquarters_and_area_office_codes(apps, schema_editor):
    database = schema_editor.connection.alias
    PBSOrganization = apps.get_model("core", "PBSOrganization")
    Headquarters = apps.get_model("core", "Headquarters")
    AreaOffice = apps.get_model("core", "AreaOffice")

    organizations = list(PBSOrganization.objects.using(database).order_by("pk"))
    for org in organizations:
        hqs = list(
            Headquarters.objects.using(database)
            .filter(organization_id=org.pk)
            .order_by("pk")
        )
        if len(hqs) > 999:
            raise RuntimeError(
                f"PBSOrganization {org.code} has more than 999 Headquarters records."
            )

        for hq_seq, hq in enumerate(hqs, start=1):
            new_hq_code = f"{org.code}-HQ{hq_seq:03d}"
            offices = list(
                AreaOffice.objects.using(database)
                .filter(headquarters_id=hq.pk)
                .order_by("pk")
            )
            if len(offices) > 99:
                raise RuntimeError(
                    f"Headquarters {hq.code} has more than 99 Area Office records."
                )

            planned_offices = []
            for ao_seq, office in enumerate(offices, start=1):
                base_prefix = _extract_area_office_base_prefix(
                    office.code,
                    org.code,
                    office.name,
                )
                new_ao_code = f"{base_prefix}{hq_seq:03d}{ao_seq:02d}"
                planned_offices.append((office, ao_seq, new_ao_code))

            # Use temporary codes first so renaming cannot hit transient UNIQUE collisions.
            for office, _, _ in planned_offices:
                office.code = f"__MIG_AO_{office.pk}__"
                office.save(using=database, update_fields=("code",))

            for office, ao_seq, new_ao_code in planned_offices:
                office.sequence = ao_seq
                office.code = new_ao_code
                office.save(using=database, update_fields=("sequence", "code"))

            hq.sequence = hq_seq
            hq.code = new_hq_code
            hq.area_office_sequence = len(offices)
            hq.save(
                using=database,
                update_fields=("sequence", "code", "area_office_sequence"),
            )

        org.headquarters_sequence = len(hqs)
        org.save(using=database, update_fields=("headquarters_sequence",))


def reverse_headquarters_and_area_office_codes(apps, schema_editor):
    database = schema_editor.connection.alias
    PBSOrganization = apps.get_model("core", "PBSOrganization")
    Headquarters = apps.get_model("core", "Headquarters")
    AreaOffice = apps.get_model("core", "AreaOffice")

    for org in PBSOrganization.objects.using(database).order_by("pk"):
        for hq in (
            Headquarters.objects.using(database)
            .filter(organization_id=org.pk)
            .order_by("pk")
        ):
            offices = list(
                AreaOffice.objects.using(database)
                .filter(headquarters_id=hq.pk)
                .order_by("pk")
            )
            prefix_counts = {}
            planned = []
            for office in offices:
                base_prefix = _extract_area_office_base_prefix(
                    office.code,
                    org.code,
                    office.name,
                )
                prefix_counts[base_prefix] = prefix_counts.get(base_prefix, 0) + 1
                seq = prefix_counts[base_prefix]
                planned.append((office, seq, f"{base_prefix}{seq:03d}"))

            for office, _, _ in planned:
                office.code = f"__REV_AO_{office.pk}__"
                office.save(using=database, update_fields=("code",))

            for office, seq, old_code in planned:
                office.sequence = seq
                office.code = old_code
                office.save(using=database, update_fields=("sequence", "code"))

            hq.code = f"{org.code}-HQ"
            hq.save(using=database, update_fields=("code",))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0009_engineer_area_office_postings"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="headquarters",
            options={"ordering": ("code",)},
        ),
        migrations.AddField(
            model_name="pbsorganization",
            name="headquarters_sequence",
            field=models.PositiveIntegerField(
                db_default=0,
                default=0,
                editable=False,
            ),
        ),
        migrations.AddField(
            model_name="headquarters",
            name="area_office_sequence",
            field=models.PositiveIntegerField(
                db_default=0,
                default=0,
                editable=False,
            ),
        ),
        migrations.AddField(
            model_name="headquarters",
            name="sequence",
            field=models.PositiveIntegerField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(
            migrate_headquarters_and_area_office_codes,
            reverse_headquarters_and_area_office_codes,
        ),
        migrations.AlterField(
            model_name="headquarters",
            name="sequence",
            field=models.PositiveIntegerField(db_default=1, editable=False),
        ),
        migrations.AddConstraint(
            model_name="headquarters",
            constraint=models.UniqueConstraint(
                fields=("organization", "sequence"),
                name="headquarters_sequence_unique_per_organization",
            ),
        ),
        migrations.AddConstraint(
            model_name="areaoffice",
            constraint=models.UniqueConstraint(
                fields=("headquarters", "sequence"),
                name="area_office_sequence_unique_per_headquarters",
            ),
        ),
    ]
