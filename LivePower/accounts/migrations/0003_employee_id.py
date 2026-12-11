from django.db import migrations, models


ROLE_PREFIXES = {
    "system_administrator": "SA",
    "agm_dgm": "AD",
    "electrical_engineer": "EE",
    "field_technician": "LM",
    "customer_support_officer": "CS",
    "electricity_consumer": "EC",
    "monitoring_team": "MT",
}


def backfill_employee_ids(apps, schema_editor):
    database = schema_editor.connection.alias
    User = apps.get_model("accounts", "User")
    EmployeeIdSequence = apps.get_model("accounts", "EmployeeIdSequence")
    for role in ROLE_PREFIXES:
        EmployeeIdSequence.objects.using(database).create(role=role, last_value=0)

    users = list(
        User.objects.using(database).order_by("role", "pk").values("pk", "role")
    )
    sequences = {role: 0 for role in ROLE_PREFIXES}
    for user in users:
        role = user["role"]
        if role not in ROLE_PREFIXES:
            raise RuntimeError(
                f"Cannot generate an Employee/User ID for unknown role {role!r}."
            )
        sequences[role] += 1
        employee_id = f"{ROLE_PREFIXES[role]}{sequences[role]:03d}"
        User.objects.using(database).filter(pk=user["pk"]).update(
            employee_id=employee_id
        )

    for role, last_value in sequences.items():
        EmployeeIdSequence.objects.using(database).filter(role=role).update(
            last_value=last_value
        )


def clear_employee_ids(apps, schema_editor):
    database = schema_editor.connection.alias
    User = apps.get_model("accounts", "User")
    User.objects.using(database).update(employee_id=None)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0002_registrationrequest"),
    ]

    operations = [
        migrations.CreateModel(
            name="EmployeeIdSequence",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("role", models.CharField(max_length=32, unique=True)),
                ("last_value", models.PositiveIntegerField(default=0)),
            ],
            options={"ordering": ("role",)},
        ),
        migrations.AddField(
            model_name="user",
            name="employee_id",
            field=models.CharField(
                blank=True,
                max_length=16,
                null=True,
            ),
        ),
        migrations.RunPython(backfill_employee_ids, clear_employee_ids),
        migrations.AlterField(
            model_name="user",
            name="employee_id",
            field=models.CharField(
                editable=False,
                max_length=16,
                unique=True,
            ),
        ),
    ]
