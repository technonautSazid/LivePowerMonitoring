from datetime import date

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models import Q


def reconcile_substation_postings(apps, schema_editor):
    Assignment = apps.get_model("core", "EngineerAreaOfficeAssignment")
    database = schema_editor.connection.alias
    assignments = list(
        Assignment.objects.using(database)
        .filter(substation__isnull=False)
        .select_related("substation__area_office")
        .order_by("user_id", "pk")
    )
    existing_active_pairs = set(
        Assignment.objects.using(database)
        .filter(is_active=True, area_office__isnull=False)
        .values_list("user_id", "area_office_id")
    )
    active_legacy_rows = {}
    for assignment in assignments:
        if assignment.is_active:
            pair = (assignment.user_id, assignment.substation.area_office_id)
            active_legacy_rows.setdefault(pair, []).append(assignment)

    retained_active_ids = set()
    for pair, rows in active_legacy_rows.items():
        if pair not in existing_active_pairs:
            retained = min(
                rows,
                key=lambda row: (row.start_date or date.min, row.created_at, row.pk),
            )
            retained_active_ids.add(retained.pk)

    for assignment in assignments:
        substation = assignment.substation
        area_office = substation.area_office
        note = (
            f"Reconciled from legacy Substation assignment {substation.name} "
            f"({substation.code}) to Area Office {area_office.name} "
            f"({area_office.code})."
        )
        assignment.remarks = (
            f"{assignment.remarks.rstrip()}\n{note}"
            if assignment.remarks.strip()
            else note
        )
        if assignment.is_active and assignment.pk not in retained_active_ids:
            assignment.is_active = False
            assignment.remarks += (
                " Duplicate active postings were consolidated without inferring "
                "a release date."
            )
        assignment.area_office_id = area_office.pk
        assignment.substation_id = None
        assignment.save(
            using=database,
            update_fields=("area_office", "substation", "is_active", "remarks"),
        )


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0008_alter_engineersubstationassignment_options_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameModel(
            old_name="EngineerSubstationAssignment",
            new_name="EngineerAreaOfficeAssignment",
        ),
        migrations.AlterModelOptions(
            name="engineerareaofficeassignment",
            options={"ordering": ("user__username", "area_office__code")},
        ),
        migrations.RemoveConstraint(
            model_name="engineerareaofficeassignment",
            name="uniq_active_eng_substation",
        ),
        migrations.RemoveConstraint(
            model_name="engineerareaofficeassignment",
            name="uniq_active_eng_area_office",
        ),
        migrations.RemoveConstraint(
            model_name="engineerareaofficeassignment",
            name="engineer_assignment_one_target",
        ),
        migrations.RunPython(
            reconcile_substation_postings,
            migrations.RunPython.noop,
        ),
        migrations.RemoveField(
            model_name="engineerareaofficeassignment",
            name="substation",
        ),
        migrations.AlterField(
            model_name="engineerareaofficeassignment",
            name="area_office",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="engineer_office_assignments",
                to="core.areaoffice",
            ),
        ),
        migrations.AlterField(
            model_name="engineerareaofficeassignment",
            name="user",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="engineer_area_office_assignments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="engineerareaofficeassignment",
            name="assigned_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="created_engineer_area_office_assignments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="engineerareaofficeassignment",
            name="released_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="released_engineer_area_office_assignments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddConstraint(
            model_name="engineerareaofficeassignment",
            constraint=models.UniqueConstraint(
                condition=Q(is_active=True),
                fields=("user", "area_office"),
                name="uniq_active_eng_area_office",
            ),
        ),
    ]
