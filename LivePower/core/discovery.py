import logging

from django.apps import apps
from django.db import connection
from django.db.utils import OperationalError

from .models import DiscoveredDatabaseModel

logger = logging.getLogger(__name__)


MODEL_CONFIG = {
    "accounts.EmployeeProfile": {
        "label": "Employee Profiles",
        "fields": (
            "employee_id",
            "user__full_name",
            "user__username",
            "designation",
            "mobile_number",
            "user__is_active",
        ),
        "field_labels": {
            "employee_id": "Employee ID",
            "user__full_name": "Full name",
            "user__username": "Username",
            "designation": "Designation",
            "mobile_number": "Mobile number",
            "user__is_active": "Account status",
        },
        "create_fields": (),
        "edit_fields": (),
        "search_fields": (
            "employee_id",
            "user__first_name",
            "user__last_name",
            "user__username",
            "mobile_number",
        ),
        "ordering": ("employee_id",),
        "role_filter_field": "designation",
        "status_filter_field": "user__is_active",
        "status_label": "Account status",
        "search_placeholder": "Search Employee ID or name",
        "select_related": ("user",),
        "allow_view": True,
        "allow_create": False,
        "allow_edit": False,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "accounts.ConsumerProfile": {
        "label": "Consumer Profiles",
        "fields": (
            "consumer_number",
            "user__full_name",
            "mobile_number",
            "area_office",
            "feeder",
            "application_status",
        ),
        "field_labels": {
            "consumer_number": "Consumer number",
            "user__full_name": "Consumer name",
            "area_office": "Area Office",
            "feeder": "Feeder",
            "application_status": "Application status",
        },
        "create_fields": (),
        "edit_fields": (),
        "search_fields": (
            "consumer_number",
            "user__first_name",
            "user__last_name",
            "user__username",
            "mobile_number",
            "device_identifier",
        ),
        "ordering": ("-created_at", "pk"),
        "area_office_filter_field": "area_office",
        "status_filter_field": "application_status",
        "status_choices": (
            ("pending", "Pending Approval"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("migration_review", "Migration Review"),
        ),
        "status_label": "Application status",
        "search_placeholder": "Search Consumer number, name, or mobile",
        "select_related": ("user", "area_office", "feeder"),
        "allow_view": True,
        "allow_create": False,
        "allow_edit": False,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "accounts.ConsumerAssignmentHistory": {
        "label": "Consumer Assignment History",
        "fields": (
            "consumer__consumer_number",
            "consumer__user__full_name",
            "area_office",
            "feeder",
            "assigned_at",
            "is_active",
        ),
        "field_labels": {
            "consumer__consumer_number": "Consumer number",
            "consumer__user__full_name": "Consumer name",
            "is_active": "Assignment status",
        },
        "create_fields": (),
        "edit_fields": (),
        "search_fields": (
            "consumer__consumer_number",
            "consumer__user__username",
            "feeder__code",
        ),
        "ordering": ("-assigned_at", "-pk"),
        "area_office_filter_field": "area_office",
        "status_filter_field": "is_active",
        "status_label": "Assignment status",
        "search_placeholder": "Search Consumer number or Feeder",
        "select_related": ("consumer__user", "area_office", "feeder"),
        "allow_view": True,
        "allow_create": False,
        "allow_edit": False,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "accounts.User": {
        "label": "Employees / Users",
        "fields": (
            "employee_id",
            "full_name",
            "username",
            "email",
            "role",
            "is_active",
        ),
        "field_labels": {
            "employee_id": "Employee ID",
            "full_name": "Full name",
            "is_active": "Account status",
        },
        "create_fields": (),
        "edit_fields": (),
        "search_fields": (
            "employee_id",
            "first_name",
            "last_name",
            "username",
            "email",
        ),
        "ordering": ("employee_id",),
        "role_filter_field": "role",
        "status_filter_field": "is_active",
        "status_label": "Account status",
        "search_placeholder": "Search Employee ID or employee name",
        "allow_view": True,
        "allow_create": False,
        "allow_edit": False,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "core.AGMAreaOfficeAssignment": {
        "label": "AGM / DGM / GM Area Office Assignments",
        "fields": (
            "user__employee_id",
            "user__full_name",
            "user__role",
            "area_office__name",
            "area_office__code",
            "is_active",
        ),
        "field_labels": {
            "user__employee_id": "Employee ID",
            "user__full_name": "Employee name",
            "user__role": "Role",
            "area_office__name": "Area Office",
            "area_office__code": "Office code",
            "is_active": "Assignment status",
        },
        "create_fields": (),
        "edit_fields": (),
        "search_fields": (
            "user__employee_id",
            "user__first_name",
            "user__last_name",
            "user__username",
        ),
        "ordering": ("user__username", "area_office__code"),
        "role_filter_field": "user__role",
        "area_office_filter_field": "area_office",
        "office_code_filter_field": "area_office__code",
        "status_filter_field": "is_active",
        "status_label": "Assignment status",
        "search_placeholder": "Search Employee ID or employee name",
        "select_related": ("user", "area_office"),
        "allow_view": True,
        "allow_create": False,
        "allow_edit": False,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "accounts.RegistrationRequest": {
        "label": "Registration Requests",
        "fields": ("full_name", "username", "email", "phone_number", "requested_role", "status"),
        "create_fields": (),
        "edit_fields": (),
        "search_fields": ("full_name", "username", "email", "phone_number"),
        "status_filter_field": "status",
        "status_choices": (
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ),
        "status_label": "Request status",
        "search_placeholder": "Search",
        "allow_view": True,
        "allow_create": False,
        "allow_edit": False,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "core.PBSOrganization": {
        "label": "PBS Organizations",
        "fields": ("name", "code", "description", "is_active"),
        "create_fields": ("name", "description", "is_active"),
        "edit_fields": ("name", "description", "is_active"),
        "search_fields": ("name", "code"),
        "status_filter_field": "is_active",
        "allow_view": True,
        "allow_create": True,
        "allow_edit": True,
        "allow_delete": False,
        "allow_superuser_delete": True,
    },
    "core.Headquarters": {
        "label": "Headquarters",
        "fields": ("organization", "name", "code", "address", "phone", "email", "is_active"),
        "create_fields": ("organization", "name", "address", "phone", "email", "description", "is_active"),
        "edit_fields": ("name", "address", "phone", "email", "description", "is_active"),
        "search_fields": ("name", "code", "address"),
        "status_filter_field": "is_active",
        "allow_view": True,
        "allow_create": True,
        "allow_edit": True,
        "allow_delete": False,
        "allow_superuser_delete": True,
    },
    "core.AreaOffice": {
        "label": "Area Offices",
        "fields": ("headquarters", "name", "code", "address", "phone", "email", "is_active"),
        "create_fields": ("headquarters", "name", "address", "phone", "email", "description", "is_active"),
        "edit_fields": ("name", "address", "phone", "email", "description", "is_active"),
        "search_fields": ("name", "code", "address", "email"),
        "status_filter_field": "is_active",
        "allow_view": True,
        "allow_create": True,
        "allow_edit": True,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "core.Substation": {
        "label": "Substations",
        "fields": ("area_office", "name", "code", "address", "phone", "email", "is_active"),
        "create_fields": ("area_office", "name", "address", "phone", "email", "description", "is_active"),
        "edit_fields": ("name", "address", "phone", "email", "description", "is_active"),
        "search_fields": ("name", "code", "address"),
        "status_filter_field": "is_active",
        "allow_view": True,
        "allow_create": True,
        "allow_edit": True,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
    "core.Feeder": {
        "label": "Feeders",
        "fields": ("substation", "name", "code", "is_active"),
        "create_fields": ("substation", "name", "description", "is_active"),
        "edit_fields": ("name", "description", "is_active"),
        "search_fields": ("name", "code", "substation__name"),
        "status_filter_field": "is_active",
        "allow_view": True,
        "allow_create": True,
        "allow_edit": True,
        "allow_delete": False,
        "allow_superuser_delete": False,
    },
}


INTERNAL_APPS = {
    "admin",
    "auth",
    "contenttypes",
    "sessions",
}


def get_model_for_key(model_key):
    app_label, model_name = model_key.split(".", 1)
    return apps.get_model(app_label, model_name)


def sync_discovered_models():
    table_names = set(connection.introspection.table_names())
    discovered_keys = set()

    for app_config in apps.get_app_configs():
        if app_config.label in INTERNAL_APPS:
            continue
        for model in app_config.get_models():
            model_key = f"{model._meta.app_label}.{model._meta.object_name}"
            if model_key not in MODEL_CONFIG:
                continue
            try:
                table_available = model._meta.db_table in table_names
            except AttributeError:
                table_available = False
            if not table_available:
                continue
            discovered_keys.add(model_key)
            try:
                DiscoveredDatabaseModel.objects.get_or_create(
                    app_label=model._meta.app_label,
                    model_name=model._meta.object_name,
                    defaults={
                        "table_name": model._meta.db_table,
                        "status": DiscoveredDatabaseModel.Status.PENDING,
                    },
                )
            except OperationalError:
                logger.warning(
                    "Skipping database model discovery for %s due to database OperationalError.",
                    model_key,
                    exc_info=True,
                )
                return

    for registry in DiscoveredDatabaseModel.objects.all():
        model_key = f"{registry.app_label}.{registry.model_name}"
        if model_key not in discovered_keys:
            if registry.status != DiscoveredDatabaseModel.Status.UNAVAILABLE:
                registry.status = DiscoveredDatabaseModel.Status.UNAVAILABLE
                registry.save(update_fields=("status", "updated_at"))
        elif registry.status == DiscoveredDatabaseModel.Status.UNAVAILABLE:
            registry.status = DiscoveredDatabaseModel.Status.PENDING
            registry.save(update_fields=("status", "updated_at"))


def approved_registry_entries():
    sync_discovered_models()
    return DiscoveredDatabaseModel.objects.filter(
        status=DiscoveredDatabaseModel.Status.APPROVED
    ).order_by("app_label", "model_name")
