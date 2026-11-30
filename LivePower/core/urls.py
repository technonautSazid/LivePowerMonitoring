from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.dashboard_redirect, name="redirect"),
    path("admin/", views.admin_dashboard, name="admin"),
    path("agm/", views.agm_dashboard, name="agm"),
    path("engineer/", views.engineer_dashboard, name="engineer"),
    path("technician/", views.technician_dashboard, name="technician"),
    path("support/", views.support_dashboard, name="support"),
    path("consumer/", views.consumer_dashboard, name="consumer"),
    path("monitoring/", views.monitoring_dashboard, name="monitoring"),
    path("modules/substations/", views.substations, name="substations"),
    path("modules/feeders/", views.feeders, name="feeders"),
    path("modules/faults/", views.faults, name="faults"),
    path("modules/maintenance/", views.maintenance, name="maintenance"),
    path("modules/complaints/", views.complaints, name="complaints"),
    path("modules/billing/", views.billing, name="billing"),
    path("modules/notifications/", views.notifications, name="notifications"),
    path("modules/reports/", views.reports, name="reports"),
    path("modules/settings/", views.settings, name="settings"),
]
