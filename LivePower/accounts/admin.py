from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .forms import AdminUserCreationForm
from .models import (
    ConsumerAssignmentHistory,
    ConsumerProfile,
    EmployeeProfile,
    User,
)
from .permissions import sync_registration_review_permission


@admin.register(EmployeeProfile)
class EmployeeProfileAdmin(admin.ModelAdmin):
    list_display = ("employee_id", "user", "designation", "mobile_number")
    list_filter = ("designation",)
    search_fields = ("employee_id", "user__username", "user__email", "mobile_number")
    readonly_fields = ("employee_number", "employee_id")


@admin.register(ConsumerProfile)
class ConsumerProfileAdmin(admin.ModelAdmin):
    list_display = (
        "consumer_number",
        "user",
        "consumer_category",
        "connection_type",
        "requested_load_kw",
        "sanctioned_load_kw",
        "area_office",
        "feeder",
        "application_status",
        "device_identifier",
    )
    list_filter = ("application_status", "consumer_category", "connection_type", "area_office")
    search_fields = (
        "consumer_number",
        "user__username",
        "user__email",
        "mobile_number",
        "device_identifier",
    )
    readonly_fields = ("consumer_sequence", "consumer_number", "requested_load_kw")


@admin.register(ConsumerAssignmentHistory)
class ConsumerAssignmentHistoryAdmin(admin.ModelAdmin):
    list_display = ("consumer", "area_office", "feeder", "assigned_at", "is_active")
    list_filter = ("is_active", "area_office")
    search_fields = ("consumer__consumer_number", "feeder__code")


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    add_form = AdminUserCreationForm
    list_display = (
        "username",
        "employee_id",
        "employee_number",
        "email",
        "mobile_number",
        "role",
        "is_active",
        "is_staff",
    )
    list_filter = ("role", "is_active", "is_staff")
    fieldsets = UserAdmin.fieldsets + (
        (
            "Application access",
            {
                "fields": (
                    "role",
                    "employee_id",
                    "employee_number",
                    "mobile_number",
                    "address",
                )
            },
        ),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Application access", {"fields": ("email", "role", "is_active")}),
    )
    readonly_fields = (*UserAdmin.readonly_fields, "employee_id", "employee_number")

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = super().get_readonly_fields(request, obj)
        if obj is not None:
            readonly_fields = (*readonly_fields, "role")
        if obj is not None and obj.pk == request.user.pk:
            return (*readonly_fields, "is_active")
        return readonly_fields

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        sync_registration_review_permission(obj)
