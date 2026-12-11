from django.contrib import admin

from .models import (
    AreaOffice,
    DiscoveredDatabaseModel,
    Headquarters,
    PBSOrganization,
)


@admin.register(PBSOrganization)
class PBSOrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    readonly_fields = ("code",)


@admin.register(Headquarters)
class HeadquartersAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "code", "phone", "email", "is_active")
    fields = ("organization", "name", "address", "phone", "email", "description", "is_active")
    readonly_fields = ("code",)


@admin.register(AreaOffice)
class AreaOfficeAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "headquarters", "phone", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "code", "address")
    readonly_fields = ("code",)


@admin.register(DiscoveredDatabaseModel)
class DiscoveredDatabaseModelAdmin(admin.ModelAdmin):
    list_display = ("model_key", "table_name", "status", "reviewed_by", "updated_at")
    list_filter = ("status",)
    search_fields = ("app_label", "model_name", "table_name")
    readonly_fields = (
        "app_label",
        "model_name",
        "table_name",
        "reviewed_by",
        "reviewed_at",
        "first_seen_at",
        "updated_at",
    )

