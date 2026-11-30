from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse

from accounts.decorators import module_access_required, role_required
from accounts.models import RegistrationRequest, User
from accounts.roles import MODULES, MODULE_ACCESS, ROLE_DASHBOARD_URLS


@login_required
def dashboard_redirect(request):
    dashboard = ROLE_DASHBOARD_URLS.get(
        request.user.role,
        ROLE_DASHBOARD_URLS[User.Role.ELECTRICITY_CONSUMER],
    )
    return redirect(reverse(dashboard))


def _dashboard_view(role, title, template_name):
    @role_required(role)
    def view(request):
        context = {
            "dashboard_title": title,
            "module_count": sum(
                role in roles for roles in MODULE_ACCESS.values()
            ),
        }
        if role == User.Role.SYSTEM_ADMINISTRATOR:
            context["registration_request_counts"] = RegistrationRequest.objects.aggregate(
                total=Count("pk"),
                pending=Count(
                    "pk",
                    filter=Q(status=RegistrationRequest.Status.PENDING),
                ),
                approved=Count(
                    "pk",
                    filter=Q(status=RegistrationRequest.Status.APPROVED),
                ),
                rejected=Count(
                    "pk",
                    filter=Q(status=RegistrationRequest.Status.REJECTED),
                ),
            )
        return render(
            request,
            template_name,
            context,
        )

    return view


admin_dashboard = _dashboard_view(
    User.Role.SYSTEM_ADMINISTRATOR,
    "System Administrator Dashboard",
    "dashboards/admin_dashboard.html",
)
agm_dashboard = _dashboard_view(
    User.Role.AGM_DGM,
    "AGM / DGM Dashboard",
    "dashboards/agm_dashboard.html",
)
engineer_dashboard = _dashboard_view(
    User.Role.ELECTRICAL_ENGINEER,
    "Electrical Engineer Dashboard",
    "dashboards/engineer_dashboard.html",
)
technician_dashboard = _dashboard_view(
    User.Role.FIELD_TECHNICIAN,
    "Line Man / Field Technician Dashboard",
    "dashboards/technician_dashboard.html",
)
support_dashboard = _dashboard_view(
    User.Role.CUSTOMER_SUPPORT_OFFICER,
    "Customer Support Officer Dashboard",
    "dashboards/support_dashboard.html",
)
consumer_dashboard = _dashboard_view(
    User.Role.ELECTRICITY_CONSUMER,
    "Electricity Consumer / Customer Dashboard",
    "dashboards/consumer_dashboard.html",
)
monitoring_dashboard = _dashboard_view(
    User.Role.MONITORING_TEAM,
    "Monitoring Team Dashboard",
    "dashboards/monitoring_dashboard.html",
)


def module_placeholder(module_slug, module_title):
    @module_access_required(module_slug)
    def view(request):
        return render(
            request,
            "placeholders/under_development.html",
            {"module_title": module_title},
        )

    return view

substations = module_placeholder(*MODULES[0])
feeders = module_placeholder(*MODULES[1])
faults = module_placeholder(*MODULES[2])
maintenance = module_placeholder(*MODULES[3])
complaints = module_placeholder(*MODULES[4])
billing = module_placeholder(*MODULES[5])
notifications = module_placeholder(*MODULES[6])
reports = module_placeholder(*MODULES[7])
settings = module_placeholder(*MODULES[8])
