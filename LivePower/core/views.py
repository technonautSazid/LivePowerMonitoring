import calendar
from datetime import date
from functools import wraps
import logging

from django.contrib.auth.decorators import login_required
from django import forms
from django.http import JsonResponse
from django.core.paginator import Paginator
from django.core import signing
from django.contrib import messages
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.db.models import Count, Prefetch, Q
from django.shortcuts import redirect, render
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from django.utils import timezone
from django.core.exceptions import PermissionDenied, ValidationError

from accounts.decorators import module_access_required, role_required
from accounts.models import (
    ConsumerProfile,
    EmployeeProfile,
    MANAGEMENT_ROLES,
    RegistrationRequest,
    User,
)
from accounts.roles import MODULES, MODULE_ACCESS, ROLE_DASHBOARD_URLS
from .forms import (
    AGMAssignmentFilterForm,
    AGMAreaOfficeAssignmentForm,
    AreaOfficeTransferForm,
    AreaOfficeForm,
    DatabaseTableFilterForm,
    EmployeePostingHistoryFilterForm,
    EngineerAreaOfficeAssignmentFilterForm,
    EngineerAreaOfficeAssignmentForm,
    FeederCreateForm,
    FeederUpdateForm,
    HeadquartersForm,
    OrganizationAreaOfficeCreateForm,
    PBSOrganizationForm,
    SubstationCreateForm,
    SubstationUpdateForm,
)
from .models import (
    AGMAreaOfficeAssignment,
    AreaOffice,
    DiscoveredDatabaseModel,
    EngineerAreaOfficeAssignment,
    Feeder,
    Headquarters,
    PBSOrganization,
    Substation,
)
from .discovery import (
    MODEL_CONFIG,
    approved_registry_entries,
    get_model_for_key,
    sync_discovered_models,
)


logger = logging.getLogger(__name__)


def _active_area_offices():
    return AreaOffice.objects.filter(
        is_active=True,
        headquarters__is_active=True,
        headquarters__organization__is_active=True,
    )


def _assigned_area_offices(user):
    if user.role == User.Role.SYSTEM_ADMINISTRATOR:
        return _active_area_offices()
    if user.role in MANAGEMENT_ROLES:
        return _active_area_offices().filter(
            agm_assignments__user=user,
            agm_assignments__is_active=True,
        ).distinct()
    if user.role == User.Role.ELECTRICAL_ENGINEER:
        return _active_area_offices().filter(
            engineer_office_assignments__user=user,
            engineer_office_assignments__is_active=True,
        ).distinct()
    return AreaOffice.objects.none()


def _visible_substations(user):
    substations = Substation.objects.select_related(
        "area_office__headquarters__organization"
    )
    if user.role == User.Role.SYSTEM_ADMINISTRATOR:
        return substations
    if user.role in MANAGEMENT_ROLES:
        return substations.filter(
            area_office__in=_assigned_area_offices(user)
        ).distinct()
    if user.role == User.Role.ELECTRICAL_ENGINEER:
        return substations.filter(
            area_office__in=_assigned_area_offices(user),
            is_active=True,
            area_office__is_active=True,
            area_office__headquarters__is_active=True,
            area_office__headquarters__organization__is_active=True,
        ).distinct()
    return Substation.objects.none()


def _manageable_substations(user):
    if user.role == User.Role.SYSTEM_ADMINISTRATOR:
        return Substation.objects.all()
    if user.role in MANAGEMENT_ROLES:
        return _visible_substations(user)
    return Substation.objects.none()


def _creation_hierarchy_scope(user):
    area_offices = _assigned_area_offices(user).filter(
        is_active=True,
        headquarters__is_active=True,
        headquarters__organization__is_active=True,
    ).distinct()
    headquarters = Headquarters.objects.filter(
        is_active=True,
        organization__is_active=True,
    )
    organizations = PBSOrganization.objects.filter(is_active=True)
    if user.role != User.Role.SYSTEM_ADMINISTRATOR:
        headquarters = headquarters.filter(area_offices__in=area_offices).distinct()
        organizations = organizations.filter(
            headquarters__in=headquarters
        ).distinct()
    substations = _manageable_substations(user).filter(
        is_active=True,
        area_office__in=area_offices,
        area_office__is_active=True,
        area_office__headquarters__is_active=True,
        area_office__headquarters__organization__is_active=True,
    )
    return organizations, headquarters, area_offices, substations


def _hierarchy_options_response(queryset, empty_message):
    options = [
        {"id": item.pk, "text": f"{item.name} ({item.code})"}
        for item in queryset
    ]
    return JsonResponse(
        {
            "options": options,
            "message": empty_message if not options else "",
        }
    )


def _parse_int_id(value):
    return int(value) if isinstance(value, str) and value.isdecimal() else None


def _request_parent_id(request, parameter):
    return _parse_int_id(request.GET.get(parameter, ""))


def _visible_feeders(user):
    feeders = Feeder.objects.select_related(
        "substation__area_office__headquarters__organization"
    )
    if user.role == User.Role.SYSTEM_ADMINISTRATOR:
        return feeders
    if user.role in MANAGEMENT_ROLES:
        return feeders.filter(
            substation__area_office__in=_assigned_area_offices(user)
        ).distinct()
    if user.role == User.Role.ELECTRICAL_ENGINEER:
        return feeders.filter(
            substation__in=_visible_substations(user),
            is_active=True,
        ).distinct()
    return Feeder.objects.none()


def _hierarchy_statistics(user):
    area_offices = _assigned_area_offices(user)
    substations = _visible_substations(user)
    feeders = _visible_feeders(user)
    return {
        "area_offices": area_offices.count(),
        "substations": substations.count(),
        "active_substations": substations.filter(is_active=True).count(),
        "feeders": feeders.count(),
        "active_feeders": feeders.filter(is_active=True).count(),
    }


@login_required
def dashboard_redirect(request):
    dashboard = ROLE_DASHBOARD_URLS.get(
        request.user.role,
        ROLE_DASHBOARD_URLS[User.Role.ELECTRICITY_CONSUMER],
    )
    return redirect(reverse(dashboard))


def _dashboard_view(role, title, template_name):
    roles = role if isinstance(role, tuple) else (role,)

    @role_required(*roles)
    def view(request):
        context = {
            "dashboard_title": title,
            "module_count": sum(
                any(allowed_role in module_roles for allowed_role in roles)
                for module_roles in MODULE_ACCESS.values()
            ),
        }
        if request.user.role in (
            User.Role.SYSTEM_ADMINISTRATOR,
            *MANAGEMENT_ROLES,
            User.Role.ELECTRICAL_ENGINEER,
        ):
            context["hierarchy_counts"] = _hierarchy_statistics(request.user)
        if request.user.role == User.Role.SYSTEM_ADMINISTRATOR:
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
            context["organization_counts"] = {
                "organizations": PBSOrganization.objects.count(),
                "active_organizations": PBSOrganization.objects.filter(is_active=True).count(),
                "inactive_organizations": PBSOrganization.objects.filter(is_active=False).count(),
                "headquarters": Headquarters.objects.count(),
                "area_offices": AreaOffice.objects.count(),
                "active_area_offices": AreaOffice.objects.filter(is_active=True).count(),
            }
            context["employee_counts"] = {
                "total": EmployeeProfile.objects.count(),
                "active": EmployeeProfile.objects.filter(user__is_active=True).count(),
            }
            context["consumer_counts"] = {
                "total": ConsumerProfile.objects.count(),
                "approved": ConsumerProfile.objects.filter(
                    application_status=ConsumerProfile.ApplicationStatus.APPROVED
                ).count(),
                "migration_review": ConsumerProfile.objects.filter(
                    application_status=ConsumerProfile.ApplicationStatus.MIGRATION_REVIEW
                ).count(),
            }
        if request.user.role == User.Role.ELECTRICITY_CONSUMER:
            context["consumer_profile"] = (
                ConsumerProfile.objects.select_related(
                    "headquarters__organization",
                    "area_office",
                    "feeder__substation",
                )
                .filter(user=request.user)
                .first()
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
    MANAGEMENT_ROLES,
    "AGM / DGM / GM Dashboard",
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
        if request.user.role == User.Role.ELECTRICITY_CONSUMER:
            consumer_profile = ConsumerProfile.objects.filter(user=request.user).first()
            if consumer_profile is not None and not consumer_profile.is_approved:
                raise PermissionDenied
        return render(
            request,
            "placeholders/under_development.html",
            {"module_title": module_title},
        )

    return view

faults = module_placeholder(*MODULES[2])
maintenance = module_placeholder(*MODULES[3])
complaints = module_placeholder(*MODULES[4])
billing = module_placeholder(*MODULES[5])
notifications = module_placeholder(*MODULES[6])
reports = module_placeholder(*MODULES[7])
settings = module_placeholder(*MODULES[8])


@module_access_required("substations")
def substations(request):
    records = _visible_substations(request.user)
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    if search:
        records = records.filter(
            Q(name__icontains=search)
            | Q(code__icontains=search)
            | Q(area_office__name__icontains=search)
            | Q(area_office__headquarters__organization__name__icontains=search)
        )
    if status == "active":
        records = records.filter(is_active=True)
    elif status == "inactive" and request.user.role != User.Role.ELECTRICAL_ENGINEER:
        records = records.filter(is_active=False)
    page = Paginator(records, 15).get_page(request.GET.get("page"))
    return render(
        request,
        "hierarchy/substation_list.html",
        {
            "substations": page,
            "search": search,
            "status": status,
            "can_manage": request.user.role
            in (User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
@require_GET
def hierarchy_headquarters_options(request):
    organizations, headquarters, _, _ = _creation_hierarchy_scope(request.user)
    organization_id = _request_parent_id(request, "organization_id")
    if not organization_id or not organizations.filter(pk=organization_id).exists():
        return _hierarchy_options_response(
            Headquarters.objects.none(),
            "Choose an active PBS Organization in your authorized scope.",
        )
    return _hierarchy_options_response(
        headquarters.filter(organization_id=organization_id).order_by("code"),
        "No active Headquarters are available for this PBS Organization.",
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
@require_GET
def hierarchy_area_office_options(request):
    _, headquarters, area_offices, _ = _creation_hierarchy_scope(request.user)
    headquarters_id = _request_parent_id(request, "headquarters_id")
    if not headquarters_id or not headquarters.filter(pk=headquarters_id).exists():
        return _hierarchy_options_response(
            AreaOffice.objects.none(),
            "Choose an active Headquarters in your authorized scope.",
        )
    return _hierarchy_options_response(
        area_offices.filter(headquarters_id=headquarters_id).order_by("code"),
        "No active Area Offices are available for this Headquarters.",
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
@require_GET
def hierarchy_substation_options(request):
    _, _, area_offices, substations = _creation_hierarchy_scope(request.user)
    area_office_id = _request_parent_id(request, "area_office_id")
    if not area_office_id or not area_offices.filter(pk=area_office_id).exists():
        return _hierarchy_options_response(
            Substation.objects.none(),
            "Choose an active Area Office in your authorized scope.",
        )
    return _hierarchy_options_response(
        substations.filter(area_office_id=area_office_id).order_by("code"),
        "No active Substations are available for this Area Office.",
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
def substation_create(request):
    organizations, headquarters, area_offices, _ = _creation_hierarchy_scope(
        request.user
    )
    initial = {}
    area_office_id = request.GET.get("area_office", "")
    if area_office_id.isdecimal():
        area_office = area_offices.filter(pk=int(area_office_id)).first()
        if area_office:
            initial.update(
                {
                    "organization": area_office.headquarters.organization,
                    "headquarters": area_office.headquarters,
                    "area_office": area_office,
                }
            )
    form = SubstationCreateForm(
        request.POST or None,
        initial=initial,
        allowed_organizations=organizations,
        allowed_headquarters=headquarters,
        allowed_area_offices=area_offices,
    )
    if request.method == "POST" and form.is_valid():
        substation = form.save()
        messages.success(
            request,
            f"Substation {substation.name} ({substation.code}) created.",
        )
        return redirect("dashboard:substation_detail", pk=substation.pk)
    return render(
        request,
        "hierarchy/substation_form.html",
        {
            "form": form,
            "is_create": True,
            "has_parent_choices": area_offices.exists(),
            "headquarters_options_url": reverse(
                "dashboard:hierarchy_headquarters_options"
            ),
            "area_office_options_url": reverse(
                "dashboard:hierarchy_area_office_options"
            ),
        },
    )


@role_required(
    User.Role.SYSTEM_ADMINISTRATOR,
    *MANAGEMENT_ROLES,
    User.Role.ELECTRICAL_ENGINEER,
)
def substation_detail(request, pk):
    substation = get_object_or_404(_visible_substations(request.user), pk=pk)
    feeders = _visible_feeders(request.user).filter(substation=substation)
    can_manage = request.user.role in (
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
    )
    return render(
        request,
        "hierarchy/substation_detail.html",
        {"substation": substation, "feeders": feeders, "can_manage": can_manage},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
def substation_update(request, pk):
    substation = get_object_or_404(_manageable_substations(request.user), pk=pk)
    form = SubstationUpdateForm(request.POST or None, instance=substation)
    if request.method == "POST" and form.is_valid():
        substation = form.save()
        messages.success(request, f"Substation {substation.name} updated.")
        return redirect("dashboard:substation_detail", pk=substation.pk)
    return render(
        request,
        "hierarchy/substation_form.html",
        {"form": form, "is_create": False, "substation": substation},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
@require_POST
def substation_toggle(request, pk):
    substation = get_object_or_404(_manageable_substations(request.user), pk=pk)
    substation.is_active = not substation.is_active
    substation.save(update_fields=("is_active", "updated_at"))
    state = "activated" if substation.is_active else "deactivated"
    messages.success(request, f"Substation {substation.name} was {state}.")
    return redirect("dashboard:substation_detail", pk=substation.pk)


@module_access_required("feeders")
def feeders(request):
    if request.user.role not in (
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
        User.Role.ELECTRICAL_ENGINEER,
    ):
        return render(
            request,
            "placeholders/under_development.html",
            {"module_title": MODULES[1][1]},
        )
    records = _visible_feeders(request.user)
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    if search:
        records = records.filter(
            Q(name__icontains=search)
            | Q(code__icontains=search)
            | Q(substation__name__icontains=search)
            | Q(substation__area_office__name__icontains=search)
        )
    if status == "active":
        records = records.filter(is_active=True)
    elif status == "inactive" and request.user.role != User.Role.ELECTRICAL_ENGINEER:
        records = records.filter(is_active=False)
    page = Paginator(records, 15).get_page(request.GET.get("page"))
    return render(
        request,
        "hierarchy/feeder_list.html",
        {
            "feeders": page,
            "search": search,
            "status": status,
            "can_manage": request.user.role
            in (User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
def feeder_create(request):
    organizations, headquarters, area_offices, substations = (
        _creation_hierarchy_scope(request.user)
    )
    initial = {}
    substation_id = request.GET.get("substation", "")
    if substation_id.isdecimal():
        substation = substations.filter(pk=int(substation_id)).first()
        if substation:
            area_office = substation.area_office
            initial.update(
                {
                    "organization": area_office.headquarters.organization,
                    "headquarters": area_office.headquarters,
                    "area_office": area_office,
                    "substation": substation,
                }
            )
    form = FeederCreateForm(
        request.POST or None,
        initial=initial,
        allowed_organizations=organizations,
        allowed_headquarters=headquarters,
        allowed_area_offices=area_offices,
        allowed_substations=substations,
    )
    if request.method == "POST" and form.is_valid():
        feeder = form.save()
        messages.success(request, f"Feeder {feeder.name} ({feeder.code}) created.")
        return redirect("dashboard:feeder_detail", pk=feeder.pk)
    return render(
        request,
        "hierarchy/feeder_form.html",
        {
            "form": form,
            "is_create": True,
            "has_parent_choices": substations.exists(),
            "headquarters_options_url": reverse(
                "dashboard:hierarchy_headquarters_options"
            ),
            "area_office_options_url": reverse(
                "dashboard:hierarchy_area_office_options"
            ),
            "substation_options_url": reverse(
                "dashboard:hierarchy_substation_options"
            ),
        },
    )


@role_required(
    User.Role.SYSTEM_ADMINISTRATOR,
    *MANAGEMENT_ROLES,
    User.Role.ELECTRICAL_ENGINEER,
)
def feeder_detail(request, pk):
    feeder = get_object_or_404(_visible_feeders(request.user), pk=pk)
    can_manage = request.user.role in (
        User.Role.SYSTEM_ADMINISTRATOR,
        *MANAGEMENT_ROLES,
    )
    return render(
        request,
        "hierarchy/feeder_detail.html",
        {"feeder": feeder, "can_manage": can_manage},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
def feeder_update(request, pk):
    feeder = get_object_or_404(_visible_feeders(request.user), pk=pk)
    form = FeederUpdateForm(request.POST or None, instance=feeder)
    if request.method == "POST" and form.is_valid():
        feeder = form.save()
        messages.success(request, f"Feeder {feeder.name} updated.")
        return redirect("dashboard:feeder_detail", pk=feeder.pk)
    return render(
        request,
        "hierarchy/feeder_form.html",
        {"form": form, "is_create": False, "feeder": feeder},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
@require_POST
def feeder_toggle(request, pk):
    feeder = get_object_or_404(_visible_feeders(request.user), pk=pk)
    feeder.is_active = not feeder.is_active
    feeder.save(update_fields=("is_active", "updated_at"))
    state = "activated" if feeder.is_active else "deactivated"
    messages.success(request, f"Feeder {feeder.name} was {state}.")
    return redirect("dashboard:feeder_detail", pk=feeder.pk)


def _sync_assignments(
    assignment_model,
    user,
    parent_field,
    selected_parents,
    allowed_parents,
    assigned_by,
    effective_date,
    transfer_reason="",
    remarks="",
):
    allowed_ids = set(allowed_parents.values_list("pk", flat=True))
    selected_by_id = {parent.pk: parent for parent in selected_parents}
    active_assignments = assignment_model.objects.select_for_update().filter(
        user=user,
        is_active=True,
        **{f"{parent_field}_id__in": allowed_ids},
    )
    active_parent_ids = set()
    for assignment in active_assignments:
        parent_id = getattr(assignment, f"{parent_field}_id")
        active_parent_ids.add(parent_id)
        if parent_id not in selected_by_id:
            if assignment.start_date and effective_date < assignment.start_date:
                raise ValidationError(
                    "The effective date cannot precede an assignment's start date."
                )
            assignment.is_active = False
            assignment.end_date = effective_date
            assignment.released_by = assigned_by
            assignment.save(
                update_fields=("is_active", "end_date", "released_by", "updated_at")
            )

    for parent in selected_parents:
        if parent.pk in active_parent_ids:
            continue
        assignment = assignment_model(
            user=user,
            assigned_by=assigned_by,
            start_date=effective_date,
            transfer_reason=transfer_reason,
            remarks=remarks,
            **{parent_field: parent},
        )
        assignment.full_clean()
        assignment.save()


def _record_assignment_transfer(
    assignment_model,
    source_assignment,
    parent_field,
    target_parent,
    actor,
    effective_date,
    transfer_reason,
    remarks,
):
    source_parent_id = getattr(source_assignment, f"{parent_field}_id")
    if source_parent_id == target_parent.pk:
        raise ValidationError("Choose a different destination for the transfer.")
    if (
        source_assignment.start_date
        and effective_date < source_assignment.start_date
    ):
        raise ValidationError(
            "The effective date cannot precede the current assignment's start date."
        )
    if assignment_model.objects.filter(
        user=source_assignment.user,
        is_active=True,
        **{parent_field: target_parent},
    ).exists():
        raise ValidationError("The employee already has this active posting.")

    source_assignment.is_active = False
    source_assignment.end_date = effective_date
    source_assignment.released_by = actor
    source_assignment.transfer_reason = transfer_reason
    source_assignment.remarks = remarks
    source_assignment.save(
        update_fields=(
            "is_active",
            "end_date",
            "released_by",
            "transfer_reason",
            "remarks",
            "updated_at",
        )
    )
    new_assignment = assignment_model(
        user=source_assignment.user,
        assigned_by=actor,
        start_date=effective_date,
        transfer_reason=transfer_reason,
        remarks=remarks,
        **{parent_field: target_parent},
    )
    new_assignment.full_clean()
    new_assignment.save()
    return new_assignment


@role_required(User.Role.SYSTEM_ADMINISTRATOR, *MANAGEMENT_ROLES)
def assignment_home(request):
    is_system_administrator = request.user.role == User.Role.SYSTEM_ADMINISTRATOR
    assignment_filters = AGMAssignmentFilterForm(request.GET)
    managers = User.objects.filter(role__in=MANAGEMENT_ROLES).annotate(
        assigned_area_office_count=Count(
            "agm_area_office_assignments",
            filter=Q(agm_area_office_assignments__is_active=True),
        )
    )
    filters = assignment_filters.cleaned_data if assignment_filters.is_valid() else {}
    officer_search = filters.get("search", "").strip()
    employee_id_search = filters.get("employee_id", "").strip()
    selected_office = filters.get("area_office")
    status = filters.get("status") or "all"
    if not is_system_administrator:
        managers = User.objects.none()
    else:
        if officer_search:
            for name_part in officer_search.split():
                managers = managers.filter(
                    Q(username__icontains=name_part)
                    | Q(first_name__icontains=name_part)
                    | Q(last_name__icontains=name_part)
                )
        if employee_id_search:
            managers = managers.filter(employee_id__icontains=employee_id_search)
        filtered_assignments = AGMAreaOfficeAssignment.objects.all()
        if status in ("active", "inactive"):
            filtered_assignments = filtered_assignments.filter(
                is_active=(status == "active")
            )
        if selected_office is not None:
            filtered_assignments = filtered_assignments.filter(
                area_office=selected_office
            )
        if status in ("active", "inactive") or selected_office is not None:
            managers = managers.filter(
                pk__in=filtered_assignments.values("user_id")
            )
        assignment_rows = (
            AGMAreaOfficeAssignment.objects.select_related(
                "area_office__headquarters__organization"
            )
            .filter(is_active=(status != "inactive"))
        )
        if selected_office is not None:
            assignment_rows = assignment_rows.filter(area_office=selected_office)
        assignment_rows = (
            assignment_rows.annotate(
                active_officer_count=Count(
                    "area_office__agm_assignments__user",
                    filter=Q(
                        area_office__agm_assignments__is_active=True,
                        area_office__agm_assignments__user__is_active=True,
                        area_office__agm_assignments__user__role__in=MANAGEMENT_ROLES,
                    ),
                    distinct=True,
                )
            )
            .order_by("area_office__code")
        )
        managers = managers.prefetch_related(
            Prefetch(
                "agm_area_office_assignments",
                queryset=assignment_rows,
                to_attr="filtered_area_office_assignments",
            )
        ).order_by("username")
    engineer_area_office_filters = EngineerAreaOfficeAssignmentFilterForm(
        request.GET,
        prefix="engineer",
    )
    engineer_filters = (
        engineer_area_office_filters.cleaned_data
        if engineer_area_office_filters.is_valid()
        else {}
    )
    office_assignment_engineers = User.objects.filter(
        role=User.Role.ELECTRICAL_ENGINEER,
        is_active=True,
    )
    engineer_search = engineer_filters.get("search", "").strip()
    engineer_id_search = engineer_filters.get("employee_id", "").strip()
    engineer_office = engineer_filters.get("area_office")
    engineer_status = engineer_filters.get("status") or "all"
    if engineer_search:
        for name_part in engineer_search.split():
            office_assignment_engineers = office_assignment_engineers.filter(
                Q(username__icontains=name_part)
                | Q(first_name__icontains=name_part)
                | Q(last_name__icontains=name_part)
            )
    if engineer_id_search:
        office_assignment_engineers = office_assignment_engineers.filter(
            employee_id__icontains=engineer_id_search
        )
    engineer_office_assignments = EngineerAreaOfficeAssignment.objects.all()
    if engineer_office is not None:
        engineer_office_assignments = engineer_office_assignments.filter(
            area_office=engineer_office
        )
    if engineer_status in ("active", "inactive"):
        engineer_office_assignments = engineer_office_assignments.filter(
            is_active=(engineer_status == "active")
        )
    if engineer_office is not None or engineer_status in ("active", "inactive"):
        office_assignment_engineers = office_assignment_engineers.filter(
            pk__in=engineer_office_assignments.values("user_id")
        )
    engineer_assignment_rows = (
        engineer_office_assignments.select_related(
            "area_office__headquarters__organization"
        )
        .annotate(
            active_engineer_count=Count(
                "area_office__engineer_office_assignments__user",
                filter=Q(
                    area_office__engineer_office_assignments__is_active=True,
                    area_office__engineer_office_assignments__user__is_active=True,
                    area_office__engineer_office_assignments__user__role=(
                        User.Role.ELECTRICAL_ENGINEER
                    ),
                ),
                distinct=True,
            )
        )
        .order_by("area_office__code", "-is_active")
    )
    office_assignment_engineers = (
        office_assignment_engineers.annotate(
            assigned_area_office_count=Count(
                "engineer_area_office_assignments",
                filter=Q(
                    engineer_area_office_assignments__is_active=True,
                ),
                distinct=True,
            )
        )
        .prefetch_related(
            Prefetch(
                "engineer_area_office_assignments",
                queryset=engineer_assignment_rows,
                to_attr="filtered_area_office_assignments",
            )
        )
        .order_by("username")
    )
    return render(
        request,
        "hierarchy/assignment_home.html",
        {
            "is_system_administrator": is_system_administrator,
            "managers": managers if is_system_administrator else (),
            "assignment_filters": assignment_filters,
            "assignment_status": status,
            "engineer_area_office_filters": engineer_area_office_filters,
            "engineer_area_office_status": engineer_status,
            "office_assignment_engineers": (
                office_assignment_engineers if is_system_administrator else ()
            ),
            "area_offices": _assigned_area_offices(request.user),
        },
    )


def _format_assignment_duration(start_date, end_date):
    if start_date is None:
        return "Unavailable"
    end_date = end_date or timezone.localdate()
    if end_date < start_date:
        return "Unavailable"

    month_difference = (end_date.year - start_date.year) * 12 + (
        end_date.month - start_date.month
    )
    while True:
        target_month = start_date.month - 1 + month_difference
        target_year = start_date.year + target_month // 12
        target_month = target_month % 12 + 1
        anchor = start_date.replace(
            year=target_year,
            month=target_month,
            day=min(start_date.day, calendar.monthrange(target_year, target_month)[1]),
        )
        if anchor <= end_date:
            break
        month_difference -= 1

    years, months = divmod(month_difference, 12)
    days = (end_date - anchor).days
    parts = []
    for amount, unit in ((years, "year"), (months, "month"), (days, "day")):
        if amount:
            parts.append(f"{amount} {unit}{'' if amount == 1 else 's'}")
    return ", ".join(parts) or "0 days"


def _assignment_history_entry(
    assignment,
    posting_name,
    posting_code,
    posting_type,
    parent_name="",
):
    return {
        "assignment": assignment,
        "user": assignment.user,
        "posting_name": posting_name,
        "posting_code": posting_code,
        "posting_type": posting_type,
        "parent_name": parent_name,
        "start_date": assignment.start_date,
        "end_date": assignment.end_date,
        "duration": _format_assignment_duration(
            assignment.start_date,
            assignment.end_date,
        ),
        "is_active": assignment.is_active,
        "assigned_by": assignment.assigned_by,
        "released_by": assignment.released_by,
        "transfer_reason": assignment.transfer_reason,
        "remarks": assignment.remarks,
        "created_at": assignment.created_at,
    }


def _history_date_range(queryset, date_from, date_to):
    if not date_from and not date_to:
        return queryset
    effective_from = date_from or date.min
    effective_to = date_to or timezone.localdate()
    return queryset.filter(
        start_date__isnull=False,
        start_date__lte=effective_to,
    ).filter(Q(end_date__gte=effective_from) | Q(end_date__isnull=True))


def _employee_posting_history_records(filters, employee=None):
    search = filters.get("search", "").strip()
    role = filters.get("role", "")
    selected_office = filters.get("area_office")
    status = filters.get("status") or "all"
    date_from = filters.get("date_from")
    date_to = filters.get("date_to")
    records = []

    if not employee or employee.role in (
        *MANAGEMENT_ROLES,
        User.Role.DESIGNATION_REVIEW_REQUIRED,
    ):
        office_assignments = AGMAreaOfficeAssignment.objects.select_related(
            "user",
            "area_office",
            "assigned_by",
            "released_by",
        )
        if employee:
            office_assignments = office_assignments.filter(user=employee)
        if role and role not in (
            *MANAGEMENT_ROLES,
            User.Role.DESIGNATION_REVIEW_REQUIRED,
        ):
            office_assignments = office_assignments.none()
        if selected_office:
            office_assignments = office_assignments.filter(area_office=selected_office)
        if status in ("active", "inactive"):
            office_assignments = office_assignments.filter(
                is_active=(status == "active")
            )
        if search:
            for term in search.split():
                office_assignments = office_assignments.filter(
                    Q(user__username__icontains=term)
                    | Q(user__first_name__icontains=term)
                    | Q(user__last_name__icontains=term)
                    | Q(user__employee_id__icontains=term)
                )
        office_assignments = _history_date_range(
            office_assignments,
            date_from,
            date_to,
        )
        records.extend(
            _assignment_history_entry(
                assignment,
                assignment.area_office.name,
                assignment.area_office.code,
                "Area Office",
            )
            for assignment in office_assignments
        )

    if not employee or employee.role == User.Role.ELECTRICAL_ENGINEER:
        engineer_assignments = EngineerAreaOfficeAssignment.objects.select_related(
            "user",
            "area_office__headquarters",
            "assigned_by",
            "released_by",
        )
        if employee:
            engineer_assignments = engineer_assignments.filter(user=employee)
        if role and role != User.Role.ELECTRICAL_ENGINEER:
            engineer_assignments = engineer_assignments.none()
        if selected_office:
            engineer_assignments = engineer_assignments.filter(
                area_office=selected_office
            )
        if status in ("active", "inactive"):
            engineer_assignments = engineer_assignments.filter(
                is_active=(status == "active")
            )
        if search:
            for term in search.split():
                engineer_assignments = engineer_assignments.filter(
                    Q(user__username__icontains=term)
                    | Q(user__first_name__icontains=term)
                    | Q(user__last_name__icontains=term)
                    | Q(user__employee_id__icontains=term)
                )
        engineer_assignments = _history_date_range(
            engineer_assignments,
            date_from,
            date_to,
        )
        records.extend(
            _assignment_history_entry(
                assignment,
                assignment.area_office.name,
                assignment.area_office.code,
                "Area Office",
                assignment.area_office.headquarters.name,
            )
            for assignment in engineer_assignments
        )

    if filters.get("sort") == "chronological":
        records.sort(
            key=lambda record: (
                record["start_date"] is None,
                record["start_date"] or date.max,
                record["created_at"],
            )
        )
    else:
        records.sort(
            key=lambda record: (
                record["start_date"] is not None,
                record["start_date"] or date.min,
                record["created_at"],
            ),
            reverse=True,
        )
    return records


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def employee_posting_history(request):
    form = EmployeePostingHistoryFilterForm(request.GET or None)
    filters = form.cleaned_data if form.is_valid() else {}
    records = _employee_posting_history_records(filters)
    return render(
        request,
        "hierarchy/employee_posting_history.html",
        {
            "form": form,
            "records": records,
            "sort": filters.get("sort") or "recent",
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def employee_posting_timeline(request, user_id):
    employee = get_object_or_404(User, pk=user_id)
    form = EmployeePostingHistoryFilterForm(
        {"sort": request.GET.get("sort", "chronological")}
    )
    filters = form.cleaned_data if form.is_valid() else {}
    records = _employee_posting_history_records(filters, employee=employee)
    return render(
        request,
        "hierarchy/employee_posting_history.html",
        {
            "form": form,
            "records": records,
            "sort": filters.get("sort") or "chronological",
            "employee": employee,
        },
    )


def _area_office_assignment_warnings(
    manager,
    selected_offices,
    closed_office_ids=(),
    assignment_model=AGMAreaOfficeAssignment,
    officer_roles=MANAGEMENT_ROLES,
):
    warnings = []
    selected_ids = {office.pk for office in selected_offices}
    current_active_assignments = list(
        assignment_model.objects.filter(
            user=manager,
            is_active=True,
            area_office__isnull=False,
            area_office__is_active=True,
            area_office__headquarters__is_active=True,
            area_office__headquarters__organization__is_active=True,
        ).select_related("area_office")
    )
    current_active_ids = {
        assignment.area_office_id for assignment in current_active_assignments
    } - set(closed_office_ids)
    new_assignment_ids = selected_ids - current_active_ids
    new_offices = [office for office in selected_offices if office.pk in new_assignment_ids]
    other_assignments = (
        assignment_model.objects.filter(
            is_active=True,
            area_office__isnull=False,
            area_office__in=new_offices,
            user__role__in=officer_roles,
            user__is_active=True,
        )
        .exclude(user=manager)
        .select_related("user", "area_office")
        .order_by("area_office__code", "user__username")
    )
    officers_by_office = {}
    offices_by_id = {office.pk: office for office in new_offices}
    for assignment in other_assignments:
        officers_by_office.setdefault(assignment.area_office_id, {})[
            assignment.user_id
        ] = assignment.user

    for office_id, other_officers in officers_by_office.items():
        office = offices_by_id[office_id]
        warnings.append(
            {
                "kind": "shared_area_office",
                "office": office,
                "officers": [manager, *other_officers.values()],
            }
        )

    if (current_active_ids and new_assignment_ids) or len(new_assignment_ids) > 1:
        warning_office_ids = current_active_ids | new_assignment_ids
        offices = list(
            AreaOffice.objects.filter(pk__in=warning_office_ids)
            .select_related("headquarters__organization")
            .order_by("code")
        )
        warnings.append(
            {
                "kind": "officer_multiple_area_offices",
                "officer": manager,
                "offices": offices,
            }
        )
    return warnings


def _assignment_conflict_payload(
    manager,
    headquarters,
    selected_offices,
    warnings,
    effective_date,
    transfer_reason,
    remarks,
    assignment_kind="agm_area_office",
):
    conflict_details = []
    for warning in warnings:
        if warning["kind"] == "shared_area_office":
            conflict_details.append(
                [
                    warning["kind"],
                    warning["office"].pk,
                    sorted(officer.pk for officer in warning["officers"]),
                ]
            )
        else:
            conflict_details.append(
                [
                    warning["kind"],
                    sorted(office.pk for office in warning["offices"]),
                ]
            )
    return {
        "manager": manager.pk,
        "headquarters": headquarters.pk if headquarters else None,
        "assignment_kind": assignment_kind,
        "selected_offices": sorted(office.pk for office in selected_offices),
        "effective_date": effective_date.isoformat(),
        "transfer_reason": transfer_reason,
        "remarks": remarks,
        "conflicts": conflict_details,
    }


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def agm_area_office_assignments(request, user_id):
    manager = get_object_or_404(
        User,
        pk=user_id,
        role__in=MANAGEMENT_ROLES,
        is_active=True,
    )
    headquarters_list = Headquarters.objects.filter(
        is_active=True,
        organization__is_active=True,
    ).order_by("code")
    selected_headquarters_id = _parse_int_id(
        request.POST.get("headquarters")
        if request.method == "POST"
        else request.GET.get("headquarters")
    )
    selected_headquarters = (
        headquarters_list.filter(pk=selected_headquarters_id).first()
        if selected_headquarters_id is not None
        else None
    )
    area_offices = (
        _active_area_offices()
        .filter(headquarters=selected_headquarters)
        .order_by("code")
        if selected_headquarters is not None
        else AreaOffice.objects.none()
    )
    active_ids = list(AGMAreaOfficeAssignment.objects.filter(
        user=manager,
        is_active=True,
        area_office__in=area_offices,
    ).values_list("area_office_id", flat=True))
    reactivate_office_id = _parse_int_id(request.GET.get("reactivate"))
    if request.method == "GET" and reactivate_office_id is not None:
        inactive_assignment = AGMAreaOfficeAssignment.objects.filter(
            user=manager,
            is_active=False,
            area_office_id=reactivate_office_id,
            area_office__in=area_offices,
        ).first()
        if inactive_assignment is not None:
            active_ids.append(inactive_assignment.area_office_id)
    form = AGMAreaOfficeAssignmentForm(
        request.POST or None,
        initial={
            "headquarters": selected_headquarters,
            "area_offices": active_ids,
        },
        allowed_headquarters=headquarters_list,
        allowed_area_offices=area_offices,
    )
    assignment_warnings = []
    assignment_confirmation = ""
    assignment_saved = False
    if request.method == "POST" and form.is_valid():
        selected_offices = list(form.cleaned_data["area_offices"])
        effective_date = (
            form.cleaned_data["effective_date"] or timezone.localdate()
        )
        transfer_reason = form.cleaned_data["transfer_reason"]
        remarks = form.cleaned_data["remarks"]
        try:
            with transaction.atomic():
                manager = User.objects.select_for_update().get(
                    pk=manager.pk,
                    role__in=MANAGEMENT_ROLES,
                    is_active=True,
                )
                list(
                    AreaOffice.objects.select_for_update()
                    .filter(pk__in=[office.pk for office in selected_offices])
                    .order_by("pk")
                    .values_list("pk", flat=True)
                )
                assignment_warnings = _area_office_assignment_warnings(
                    manager,
                    selected_offices,
                )
                if assignment_warnings:
                    expected_confirmation = _assignment_conflict_payload(
                        manager,
                        selected_headquarters,
                        selected_offices,
                        assignment_warnings,
                        effective_date,
                        transfer_reason,
                        remarks,
                    )
                    if request.POST.get("confirm_conflicts") == "yes":
                        try:
                            reviewed_confirmation = signing.loads(
                                request.POST.get("conflict_confirmation", ""),
                                salt="core.area-office-assignment-conflicts",
                                max_age=600,
                            )
                        except signing.BadSignature:
                            reviewed_confirmation = None
                        if reviewed_confirmation != expected_confirmation:
                            form.add_error(
                                None,
                                "Assignment details have changed. Review the current "
                                "warnings and confirm again.",
                            )
                            assignment_confirmation = signing.dumps(
                                expected_confirmation,
                                salt="core.area-office-assignment-conflicts",
                            )
                        else:
                            assignment_warnings = []
                    if assignment_warnings and not assignment_confirmation:
                        assignment_confirmation = signing.dumps(
                            expected_confirmation,
                            salt="core.area-office-assignment-conflicts",
                        )

                if not assignment_warnings:
                    _sync_assignments(
                        AGMAreaOfficeAssignment,
                        manager,
                        "area_office",
                        selected_offices,
                        area_offices,
                        request.user,
                        effective_date,
                        transfer_reason,
                        remarks,
                    )
                    assignment_saved = True
        except ValidationError as error:
            form.add_error(None, error)
    if assignment_saved:
        messages.success(
            request,
            f"Area Office assignments saved for {manager.username}.",
        )
        return redirect("dashboard:assignment_home")
    assignment_history = (
        AGMAreaOfficeAssignment.objects.filter(user=manager)
        .select_related("area_office__headquarters__organization")
        .annotate(
            active_officer_count=Count(
                "area_office__agm_assignments__user",
                filter=Q(
                    area_office__agm_assignments__is_active=True,
                    area_office__agm_assignments__user__is_active=True,
                    area_office__agm_assignments__user__role__in=MANAGEMENT_ROLES,
                ),
                distinct=True,
            )
        )
        .order_by("area_office__code")
    )
    return render(
        request,
        "hierarchy/assignment_form.html",
        {
            "form": form,
            "target_user": manager,
            "assignment_title": "Assign Area Offices",
            "is_agm_assignment": True,
            "selected_headquarters": selected_headquarters,
            "assignment_warnings": assignment_warnings,
            "assignment_confirmation": assignment_confirmation,
            "assignment_history": assignment_history,
            "cancel_url": (
                f"{reverse('dashboard:agm_area_office_assignments', args=(manager.pk,))}"
                f"?headquarters={selected_headquarters.pk}"
                if selected_headquarters
                else reverse(
                    "dashboard:agm_area_office_assignments",
                    args=(manager.pk,),
                )
            ),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_POST
def agm_area_office_assignment_unassign(request, user_id, assignment_id):
    manager = get_object_or_404(
        User,
        pk=user_id,
        role__in=MANAGEMENT_ROLES,
        is_active=True,
    )
    with transaction.atomic():
        assignment = get_object_or_404(
            AGMAreaOfficeAssignment.objects.select_for_update(),
            pk=assignment_id,
            user=manager,
        )
        if assignment.is_active:
            release_date = timezone.localdate()
            if assignment.start_date and release_date < assignment.start_date:
                messages.error(
                    request,
                    "The release date cannot precede this assignment's start date.",
                )
            else:
                assignment.is_active = False
                assignment.end_date = release_date
                assignment.released_by = request.user
                assignment.save(
                    update_fields=("is_active", "end_date", "released_by", "updated_at")
                )
                messages.success(
                    request,
                    f"{assignment.area_office.name} was unassigned from {manager.username}.",
                )
        else:
            messages.info(request, "This Area Office assignment is already inactive.")
    return redirect(
        f"{reverse('dashboard:agm_area_office_assignments', args=(manager.pk,))}"
        f"?headquarters={assignment.area_office.headquarters_id}"
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def agm_area_office_assignment_transfer(request, user_id, assignment_id):
    manager = get_object_or_404(
        User,
        pk=user_id,
        role__in=MANAGEMENT_ROLES,
        is_active=True,
    )
    source_assignment = get_object_or_404(
        AGMAreaOfficeAssignment.objects.select_related("area_office__headquarters"),
        pk=assignment_id,
        user=manager,
        is_active=True,
    )
    allowed_area_offices = _active_area_offices().exclude(
        pk=source_assignment.area_office_id
    ).order_by("code")
    form = AreaOfficeTransferForm(
        request.POST or None,
        allowed_area_offices=allowed_area_offices,
    )
    assignment_warnings = []
    assignment_confirmation = ""
    assignment_saved = False

    if request.method == "POST" and form.is_valid():
        target_office = form.cleaned_data["new_area_office"]
        effective_date = form.cleaned_data["effective_date"] or timezone.localdate()
        transfer_reason = form.cleaned_data["transfer_reason"]
        remarks = form.cleaned_data["remarks"]
        try:
            with transaction.atomic():
                manager = User.objects.select_for_update().get(
                    pk=manager.pk,
                    role__in=MANAGEMENT_ROLES,
                    is_active=True,
                )
                source_assignment = AGMAreaOfficeAssignment.objects.select_for_update().get(
                    pk=source_assignment.pk,
                    user=manager,
                    is_active=True,
                )
                target_office = AreaOffice.objects.select_for_update().select_related(
                    "headquarters"
                ).get(
                    pk=target_office.pk,
                    is_active=True,
                    headquarters__is_active=True,
                    headquarters__organization__is_active=True,
                )
                if AGMAreaOfficeAssignment.objects.filter(
                    user=manager,
                    area_office=target_office,
                    is_active=True,
                ).exists():
                    form.add_error(
                        "new_area_office",
                        "The officer already has an active assignment to this Area Office.",
                    )
                else:
                    assignment_warnings = _area_office_assignment_warnings(
                        manager,
                        [target_office],
                        closed_office_ids=(source_assignment.area_office_id,),
                    )
                    if assignment_warnings:
                        expected_confirmation = _assignment_conflict_payload(
                            manager,
                            target_office.headquarters,
                            [target_office],
                            assignment_warnings,
                            effective_date,
                            transfer_reason,
                            remarks,
                        )
                        expected_confirmation["source_assignment"] = (
                            source_assignment.pk
                        )
                        if request.POST.get("confirm_conflicts") == "yes":
                            try:
                                reviewed_confirmation = signing.loads(
                                    request.POST.get("conflict_confirmation", ""),
                                    salt="core.area-office-assignment-conflicts",
                                    max_age=600,
                                )
                            except signing.BadSignature:
                                reviewed_confirmation = None
                            if reviewed_confirmation != expected_confirmation:
                                form.add_error(
                                    None,
                                    "Assignment details have changed. Review the current "
                                    "warnings and confirm again.",
                                )
                                assignment_confirmation = signing.dumps(
                                    expected_confirmation,
                                    salt="core.area-office-assignment-conflicts",
                                )
                            else:
                                assignment_warnings = []
                        if assignment_warnings and not assignment_confirmation:
                            assignment_confirmation = signing.dumps(
                                expected_confirmation,
                                salt="core.area-office-assignment-conflicts",
                            )

                    if not assignment_warnings and not form.errors:
                        _record_assignment_transfer(
                            AGMAreaOfficeAssignment,
                            source_assignment,
                            "area_office",
                            target_office,
                            request.user,
                            effective_date,
                            transfer_reason,
                            remarks,
                        )
                        assignment_saved = True
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(
                None,
                "The assignment changed while the transfer was being saved. Review and retry.",
            )

    if assignment_saved:
        messages.success(
            request,
            f"{manager.username}'s Area Office posting was transferred to "
            f"{form.cleaned_data['new_area_office'].name}.",
        )
        return redirect(
            f"{reverse('dashboard:agm_area_office_assignments', args=(manager.pk,))}"
            f"?headquarters={form.cleaned_data['new_area_office'].headquarters_id}"
        )

    return render(
        request,
        "hierarchy/assignment_transfer_form.html",
        {
            "form": form,
            "employee": manager,
            "source_assignment": source_assignment,
            "source_name": source_assignment.area_office.name,
            "source_code": source_assignment.area_office.code,
            "assignment_warnings": assignment_warnings,
            "assignment_confirmation": assignment_confirmation,
            "cancel_url": (
                f"{reverse('dashboard:agm_area_office_assignments', args=(manager.pk,))}"
                f"?headquarters={source_assignment.area_office.headquarters_id}"
            ),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def engineer_area_office_assignments(request, user_id):
    engineer = get_object_or_404(
        User,
        pk=user_id,
        role=User.Role.ELECTRICAL_ENGINEER,
        is_active=True,
    )
    area_offices = _active_area_offices().order_by("code")
    active_ids = EngineerAreaOfficeAssignment.objects.filter(
        user=engineer,
        area_office__in=area_offices,
        is_active=True,
    ).values_list("area_office_id", flat=True)
    form = EngineerAreaOfficeAssignmentForm(
        request.POST or None,
        initial={"area_offices": active_ids},
        allowed_area_offices=area_offices,
    )
    assignment_warnings = []
    assignment_confirmation = ""
    assignment_saved = False

    if request.method == "POST" and form.is_valid():
        selected_offices = list(form.cleaned_data["area_offices"])
        effective_date = form.cleaned_data["effective_date"] or timezone.localdate()
        transfer_reason = form.cleaned_data["transfer_reason"]
        remarks = form.cleaned_data["remarks"]
        try:
            with transaction.atomic():
                engineer = User.objects.select_for_update().get(
                    pk=engineer.pk,
                    role=User.Role.ELECTRICAL_ENGINEER,
                    is_active=True,
                )
                list(
                    AreaOffice.objects.select_for_update()
                    .filter(pk__in=[office.pk for office in selected_offices])
                    .order_by("pk")
                    .values_list("pk", flat=True)
                )
                assignment_warnings = _area_office_assignment_warnings(
                    engineer,
                    selected_offices,
                    assignment_model=EngineerAreaOfficeAssignment,
                    officer_roles=(User.Role.ELECTRICAL_ENGINEER,),
                )
                if assignment_warnings:
                    expected_confirmation = _assignment_conflict_payload(
                        engineer,
                        None,
                        selected_offices,
                        assignment_warnings,
                        effective_date,
                        transfer_reason,
                        remarks,
                        assignment_kind="engineer_area_office",
                    )
                    if request.POST.get("confirm_conflicts") == "yes":
                        try:
                            reviewed_confirmation = signing.loads(
                                request.POST.get("conflict_confirmation", ""),
                                salt="core.area-office-assignment-conflicts",
                                max_age=600,
                            )
                        except signing.BadSignature:
                            reviewed_confirmation = None
                        if reviewed_confirmation != expected_confirmation:
                            form.add_error(
                                None,
                                "Assignment details have changed. Review the current "
                                "warnings and confirm again.",
                            )
                            assignment_confirmation = signing.dumps(
                                expected_confirmation,
                                salt="core.area-office-assignment-conflicts",
                            )
                        else:
                            assignment_warnings = []
                    if assignment_warnings and not assignment_confirmation:
                        assignment_confirmation = signing.dumps(
                            expected_confirmation,
                            salt="core.area-office-assignment-conflicts",
                        )

                if not assignment_warnings and not form.errors:
                    _sync_assignments(
                        EngineerAreaOfficeAssignment,
                        engineer,
                        "area_office",
                        selected_offices,
                        area_offices,
                        request.user,
                        effective_date,
                        transfer_reason,
                        remarks,
                    )
                    assignment_saved = True
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(
                None,
                "The assignment changed while it was being saved. Review and retry.",
            )

    if assignment_saved:
        messages.success(
            request,
            f"Area Office assignments saved for {engineer.username}.",
        )
        return redirect("dashboard:assignment_home")

    assignment_history = (
        EngineerAreaOfficeAssignment.objects.filter(
            user=engineer,
            area_office__isnull=False,
        )
        .select_related("area_office__headquarters")
        .annotate(
            active_engineer_count=Count(
                "area_office__engineer_office_assignments__user",
                filter=Q(
                    area_office__engineer_office_assignments__is_active=True,
                    area_office__engineer_office_assignments__user__is_active=True,
                    area_office__engineer_office_assignments__user__role=(
                        User.Role.ELECTRICAL_ENGINEER
                    ),
                ),
                distinct=True,
            )
        )
        .order_by("area_office__code", "-created_at")
    )
    return render(
        request,
        "hierarchy/assignment_form.html",
        {
            "form": form,
            "target_user": engineer,
            "assignment_title": "Assign Area Offices to Engineer",
            "is_agm_assignment": False,
            "is_engineer_area_office_assignment": True,
            "show_area_offices": True,
            "assignment_warnings": assignment_warnings,
            "assignment_confirmation": assignment_confirmation,
            "assignment_history": assignment_history,
            "cancel_url": reverse("dashboard:assignment_home"),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_POST
def engineer_area_office_assignment_unassign(request, user_id, assignment_id):
    engineer = get_object_or_404(
        User,
        pk=user_id,
        role=User.Role.ELECTRICAL_ENGINEER,
        is_active=True,
    )
    with transaction.atomic():
        assignment = get_object_or_404(
            EngineerAreaOfficeAssignment.objects.select_for_update(),
            pk=assignment_id,
            user=engineer,
            area_office__isnull=False,
        )
        if assignment.is_active:
            release_date = timezone.localdate()
            if assignment.start_date and release_date < assignment.start_date:
                messages.error(
                    request,
                    "The release date cannot precede this assignment's start date.",
                )
            else:
                assignment.is_active = False
                assignment.end_date = release_date
                assignment.released_by = request.user
                assignment.save(
                    update_fields=("is_active", "end_date", "released_by", "updated_at")
                )
                messages.success(
                    request,
                    f"{assignment.area_office.name} was unassigned from "
                    f"{engineer.username}.",
                )
        else:
            messages.info(request, "This Area Office assignment is already inactive.")
    return redirect(
        "dashboard:engineer_area_office_assignments",
        user_id=engineer.pk,
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def engineer_area_office_assignment_transfer(request, user_id, assignment_id):
    engineer = get_object_or_404(
        User,
        pk=user_id,
        role=User.Role.ELECTRICAL_ENGINEER,
        is_active=True,
    )
    source_assignment = get_object_or_404(
        EngineerAreaOfficeAssignment.objects.select_related(
            "area_office__headquarters"
        ),
        pk=assignment_id,
        user=engineer,
        is_active=True,
        area_office__isnull=False,
    )
    allowed_area_offices = _active_area_offices().exclude(
        pk=source_assignment.area_office_id
    ).order_by("code")
    form = AreaOfficeTransferForm(
        request.POST or None,
        allowed_area_offices=allowed_area_offices,
    )
    assignment_warnings = []
    assignment_confirmation = ""
    assignment_saved = False

    if request.method == "POST" and form.is_valid():
        target_office = form.cleaned_data["new_area_office"]
        effective_date = form.cleaned_data["effective_date"] or timezone.localdate()
        transfer_reason = form.cleaned_data["transfer_reason"]
        remarks = form.cleaned_data["remarks"]
        try:
            with transaction.atomic():
                engineer = User.objects.select_for_update().get(
                    pk=engineer.pk,
                    role=User.Role.ELECTRICAL_ENGINEER,
                    is_active=True,
                )
                source_assignment = (
                    EngineerAreaOfficeAssignment.objects.select_for_update().get(
                        pk=source_assignment.pk,
                        user=engineer,
                        is_active=True,
                        area_office__isnull=False,
                    )
                )
                target_office = AreaOffice.objects.select_for_update().get(
                    pk=target_office.pk,
                    is_active=True,
                    headquarters__is_active=True,
                    headquarters__organization__is_active=True,
                )
                if EngineerAreaOfficeAssignment.objects.filter(
                    user=engineer,
                    area_office=target_office,
                    is_active=True,
                ).exists():
                    form.add_error(
                        "new_area_office",
                        "The engineer already has an active assignment to this Area Office.",
                    )
                else:
                    assignment_warnings = _area_office_assignment_warnings(
                        engineer,
                        [target_office],
                        closed_office_ids=(source_assignment.area_office_id,),
                        assignment_model=EngineerAreaOfficeAssignment,
                        officer_roles=(User.Role.ELECTRICAL_ENGINEER,),
                    )
                    if assignment_warnings:
                        expected_confirmation = _assignment_conflict_payload(
                            engineer,
                            None,
                            [target_office],
                            assignment_warnings,
                            effective_date,
                            transfer_reason,
                            remarks,
                            assignment_kind="engineer_area_office",
                        )
                        expected_confirmation["source_assignment"] = (
                            source_assignment.pk
                        )
                        if request.POST.get("confirm_conflicts") == "yes":
                            try:
                                reviewed_confirmation = signing.loads(
                                    request.POST.get("conflict_confirmation", ""),
                                    salt="core.area-office-assignment-conflicts",
                                    max_age=600,
                                )
                            except signing.BadSignature:
                                reviewed_confirmation = None
                            if reviewed_confirmation != expected_confirmation:
                                form.add_error(
                                    None,
                                    "Assignment details have changed. Review the current "
                                    "warnings and confirm again.",
                                )
                                assignment_confirmation = signing.dumps(
                                    expected_confirmation,
                                    salt="core.area-office-assignment-conflicts",
                                )
                            else:
                                assignment_warnings = []
                        if assignment_warnings and not assignment_confirmation:
                            assignment_confirmation = signing.dumps(
                                expected_confirmation,
                                salt="core.area-office-assignment-conflicts",
                            )

                    if not assignment_warnings and not form.errors:
                        _record_assignment_transfer(
                            EngineerAreaOfficeAssignment,
                            source_assignment,
                            "area_office",
                            target_office,
                            request.user,
                            effective_date,
                            transfer_reason,
                            remarks,
                        )
                        assignment_saved = True
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(
                None,
                "The assignment changed while the transfer was being saved. Review and retry.",
            )

    if assignment_saved:
        messages.success(
            request,
            f"{engineer.username}'s Area Office posting was transferred to "
            f"{form.cleaned_data['new_area_office'].name}.",
        )
        return redirect(
            "dashboard:engineer_area_office_assignments",
            user_id=engineer.pk,
        )

    return render(
        request,
        "hierarchy/assignment_transfer_form.html",
        {
            "form": form,
            "employee": engineer,
            "source_assignment": source_assignment,
            "source_name": source_assignment.area_office.name,
            "source_code": source_assignment.area_office.code,
            "assignment_warnings": assignment_warnings,
            "assignment_confirmation": assignment_confirmation,
            "cancel_url": reverse(
                "dashboard:engineer_area_office_assignments",
                args=(engineer.pk,),
            ),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def organization_list(request):
    organizations = (
        PBSOrganization.objects.select_related("headquarters")
        .annotate(office_count=Count("headquarters__area_offices"))
        .order_by("code")
    )
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    if search:
        organizations = organizations.filter(
            Q(name__icontains=search)
            | Q(code__icontains=search)
            | Q(headquarters__code__icontains=search)
        )
    if status == "active":
        organizations = organizations.filter(is_active=True)
    elif status == "inactive":
        organizations = organizations.filter(is_active=False)
    page = Paginator(organizations, 15).get_page(request.GET.get("page"))
    return render(
        request,
        "organization/organization_list.html",
        {"organizations": page, "search": search, "status": status},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def organization_create(request):
    form = PBSOrganizationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        organization = form.save()
        messages.success(request, f"PBS organization {organization.name} created.")
        return redirect("dashboard:organization_detail", pk=organization.pk)
    return render(
        request,
        "organization/organization_form.html",
        {"form": form, "is_create": True},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def organization_detail(request, pk):
    organization = get_object_or_404(
        PBSOrganization.objects.select_related("headquarters").annotate(
            office_count=Count("headquarters__area_offices")
        ),
        pk=pk,
    )
    area_offices = AreaOffice.objects.filter(
        headquarters__organization=organization
    ).order_by("code")
    return render(
        request,
        "organization/organization_detail.html",
        {"organization": organization, "area_offices": area_offices},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def organization_update(request, pk):
    organization = get_object_or_404(PBSOrganization, pk=pk)
    form = PBSOrganizationForm(request.POST or None, instance=organization)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"PBS organization {organization.name} updated.")
        return redirect("dashboard:organization_detail", pk=organization.pk)
    return render(
        request,
        "organization/organization_form.html",
        {"form": form, "is_create": False, "organization": organization},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_POST
def organization_toggle(request, pk):
    organization = get_object_or_404(PBSOrganization, pk=pk)
    organization.is_active = not organization.is_active
    organization.save(update_fields=("is_active", "updated_at"))
    state = "activated" if organization.is_active else "deactivated"
    messages.success(request, f"PBS organization {organization.name} was {state}.")
    return redirect("dashboard:organization_detail", pk=organization.pk)


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def headquarters(request):
    organization_id = _parse_int_id(
        request.POST.get("organization")
        if request.method == "POST"
        else request.GET.get("organization")
    )
    organizations = PBSOrganization.objects.filter(is_active=True)
    selected_organization = (
        organizations.filter(pk=organization_id).first()
        if organization_id is not None
        else None
    )
    headquarters = (
        Headquarters.objects.select_related("organization").filter(
            organization=selected_organization
        ).first()
        if selected_organization is not None
        else None
    )
    form = HeadquartersForm(request.POST or None, instance=headquarters)
    if request.method == "POST" and form.is_valid():
        try:
            headquarters = form.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Headquarters details saved.")
            return redirect(
                "dashboard:organization_detail",
                pk=headquarters.organization_id,
            )
    return render(
        request,
        "organization/headquarters.html",
        {
            "form": form,
            "headquarters": headquarters,
            "organizations": organizations,
            "selected_organization_id": str(organization_id or ""),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def area_office_list(request):
    offices = AreaOffice.objects.select_related("headquarters__organization")
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    organization_id = request.GET.get("organization", "")
    if search:
        offices = offices.filter(
            Q(name__icontains=search)
            | Q(code__icontains=search)
            | Q(address__icontains=search)
            | Q(email__icontains=search)
        )
    if status == "active":
        offices = offices.filter(is_active=True)
    elif status == "inactive":
        offices = offices.filter(is_active=False)
    organization_id_int = _parse_int_id(organization_id)
    if organization_id_int is not None:
        offices = offices.filter(headquarters__organization_id=organization_id_int)
    elif organization_id:
        offices = offices.none()
    page = Paginator(offices, 15).get_page(request.GET.get("page"))
    return render(
        request,
        "organization/area_office_list.html",
        {
            "offices": page,
            "search": search,
            "status": status,
            "organization_id": organization_id,
            "organizations": PBSOrganization.objects.all(),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def area_office_detail(request, pk):
    office = get_object_or_404(
        AreaOffice.objects.select_related("headquarters"),
        pk=pk,
    )
    return render(
        request,
        "organization/area_office_detail.html",
        {"office": office},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def area_office_create(request):
    if not Headquarters.objects.filter(is_active=True).exists():
        messages.error(request, "Create and activate the headquarters before adding area offices.")
        return redirect("dashboard:headquarters")
    initial = {}
    headquarters_id = request.GET.get("headquarters", "")
    if headquarters_id.isdecimal():
        initial_headquarters = Headquarters.objects.filter(
            pk=int(headquarters_id),
            is_active=True,
        ).first()
        if initial_headquarters:
            initial["headquarters"] = initial_headquarters
    form = AreaOfficeForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            office = form.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Area office {office.name} ({office.code}) created.")
            return redirect("dashboard:area_office_detail", pk=office.pk)
    return render(
        request,
        "organization/area_office_form.html",
        {"form": form, "is_create": True},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def organization_area_office_create(request, organization_id):
    organization = get_object_or_404(PBSOrganization, pk=organization_id)
    headquarters = Headquarters.objects.filter(
        organization=organization,
        is_active=True,
    ).first()
    if headquarters is None:
        messages.error(
            request,
            f"{organization.name} needs an active Headquarters before you can add an Area Office.",
        )
        return redirect("dashboard:organization_detail", pk=organization.pk)

    form = OrganizationAreaOfficeCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        office = form.save(commit=False)
        office.headquarters = headquarters
        try:
            office.full_clean()
            office.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Area office {office.name} ({office.code}) created.")
            return redirect("dashboard:area_office_detail", pk=office.pk)
    return render(
        request,
        "organization/area_office_form.html",
        {
            "form": form,
            "is_create": True,
            "organization": organization,
            "headquarters": headquarters,
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def area_office_update(request, pk):
    office = get_object_or_404(AreaOffice, pk=pk)
    form = AreaOfficeForm(request.POST or None, instance=office)
    if request.method == "POST" and form.is_valid():
        updated_office = form.save()
        messages.success(request, f"Area office {updated_office.name} updated.")
        return redirect("dashboard:area_office_detail", pk=updated_office.pk)
    return render(
        request,
        "organization/area_office_form.html",
        {"form": form, "is_create": False, "office": office},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_POST
def area_office_toggle(request, pk):
    office = get_object_or_404(AreaOffice, pk=pk)
    office.is_active = not office.is_active
    office.save(update_fields=("is_active", "updated_at"))
    state = "activated" if office.is_active else "deactivated"
    messages.success(request, f"Area office {office.name} was {state}.")
    return redirect("dashboard:area_office_detail", pk=office.pk)


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_POST
def area_office_delete(request, pk):
    office = get_object_or_404(AreaOffice, pk=pk)
    office_name = office.name
    organization_id = office.headquarters.organization_id
    return_to_organization = request.POST.get("return_to") == "organization_detail"
    try:
        office.delete()
    except ProtectedError:
        messages.error(
            request,
            f"Area office {office_name} cannot be deleted because other records depend on it.",
        )
        if return_to_organization:
            return redirect("dashboard:organization_detail", pk=organization_id)
        return redirect("dashboard:area_office_detail", pk=office.pk)
    messages.success(request, f"Area office {office_name} was permanently deleted.")
    if return_to_organization:
        return redirect("dashboard:organization_detail", pk=organization_id)
    return redirect("dashboard:area_office_list")


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_POST
def headquarters_delete(request, pk):
    headquarters = get_object_or_404(Headquarters, pk=pk)
    organization_id = headquarters.organization_id
    headquarters_name = headquarters.name
    try:
        headquarters.delete()
    except ProtectedError:
        messages.error(
            request,
            f"Headquarters {headquarters_name} cannot be deleted while dependent area offices exist.",
        )
        return redirect(
            f"{reverse('dashboard:headquarters')}?organization={organization_id}"
        )
    messages.success(request, f"Headquarters {headquarters_name} was permanently deleted.")
    return redirect(
        f"{reverse('dashboard:headquarters')}?organization={organization_id}"
    )


def database_management_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not (
            request.user.is_superuser
            or request.user.role == User.Role.SYSTEM_ADMINISTRATOR
        ):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)

    return wrapped


@database_management_required
def database_management(request):
    sync_discovered_models()
    entries = DiscoveredDatabaseModel.objects.all().order_by("status", "app_label", "model_name")
    table_items = []
    for entry in entries:
        config = MODEL_CONFIG.get(entry.model_key)
        if not config:
            continue
        item = {"entry": entry, "config": config, "count": None}
        if entry.status == DiscoveredDatabaseModel.Status.APPROVED:
            try:
                item["count"] = get_model_for_key(entry.model_key).objects.count()
            except (DatabaseError, LookupError):
                logger.exception(
                    "Unable to count records for database management model %s.",
                    entry.model_key,
                )
                item["count"] = None
        table_items.append(item)
    return render(
        request,
        "database_management/index.html",
        {"table_items": table_items},
    )


@database_management_required
@require_POST
def discovered_model_approve(request, pk):
    entry = get_object_or_404(DiscoveredDatabaseModel, pk=pk)
    if entry.model_key not in MODEL_CONFIG:
        messages.error(request, "This model is not in the database management allowlist.")
        return redirect("dashboard:database_management")
    entry.status = DiscoveredDatabaseModel.Status.APPROVED
    entry.reviewed_by = request.user
    entry.reviewed_at = timezone.now()
    entry.save(update_fields=("status", "reviewed_by", "reviewed_at", "updated_at"))
    messages.success(request, f"{entry.model_key} was approved for Database Management.")
    return redirect("dashboard:database_management")


@database_management_required
@require_POST
def discovered_model_reject(request, pk):
    entry = get_object_or_404(DiscoveredDatabaseModel, pk=pk)
    entry.status = DiscoveredDatabaseModel.Status.REJECTED
    entry.reviewed_by = request.user
    entry.reviewed_at = timezone.now()
    entry.save(update_fields=("status", "reviewed_by", "reviewed_at", "updated_at"))
    messages.success(request, f"{entry.model_key} was rejected.")
    return redirect("dashboard:database_management")


def _approved_entry(model_key):
    return DiscoveredDatabaseModel.objects.filter(
        app_label=model_key.split(".", 1)[0],
        model_name=model_key.split(".", 1)[1],
        status=DiscoveredDatabaseModel.Status.APPROVED,
    ).first()


@database_management_required
def database_table_list(request, model_key):
    if model_key not in MODEL_CONFIG:
        raise PermissionDenied
    config = MODEL_CONFIG[model_key]
    if not config["allow_view"]:
        raise PermissionDenied
    entry = _approved_entry(model_key)
    if not entry:
        raise PermissionDenied
    model = get_model_for_key(model_key)
    records = model.objects.all().order_by(*config.get("ordering", (model._meta.pk.name,)))
    if config.get("select_related"):
        records = records.select_related(*config["select_related"])
    filter_form = DatabaseTableFilterForm(config, request.GET)
    if filter_form.is_valid():
        filters = filter_form.cleaned_data
        search = filters["search"].strip()
        for search_term in search.split():
            search_query = Q()
            for field_name in config["search_fields"]:
                search_query |= Q(**{f"{field_name}__icontains": search_term})
            records = records.filter(search_query)
        if filters.get("role") and config.get("role_filter_field"):
            records = records.filter(
                **{config["role_filter_field"]: filters["role"]}
            )
        if filters.get("area_office") and config.get("area_office_filter_field"):
            records = records.filter(
                **{config["area_office_filter_field"]: filters["area_office"]}
            )
        if filters.get("office_code") and config.get("office_code_filter_field"):
            records = records.filter(
                **{
                    f"{config['office_code_filter_field']}__icontains":
                        filters["office_code"].strip()
                }
            )
        status_field = config.get("status_filter_field")
        if filters.get("status") and status_field:
            status_value = filters["status"]
            if status_field.endswith("is_active"):
                status_value = status_value == "active"
            records = records.filter(**{status_field: status_value})
    else:
        search = ""
    page = Paginator(records, 20).get_page(request.GET.get("page"))
    query_params = request.GET.copy()
    query_params.pop("page", None)
    return render(
        request,
        "database_management/table_list.html",
        {
            "entry": entry,
            "config": config,
            "model_key": model_key,
            "records": page,
            "search": search,
            "filter_form": filter_form,
            "pagination_query": query_params.urlencode(),
        },
    )


@database_management_required
def database_table_form(request, model_key, pk=None):
    if model_key not in MODEL_CONFIG:
        raise PermissionDenied
    entry = _approved_entry(model_key)
    if not entry:
        raise PermissionDenied
    model = get_model_for_key(model_key)
    config = MODEL_CONFIG[model_key]
    if not config["allow_view"]:
        raise PermissionDenied
    is_create = pk is None
    if is_create and not config["allow_create"]:
        raise PermissionDenied
    if not is_create and not config["allow_edit"]:
        raise PermissionDenied
    instance = get_object_or_404(model, pk=pk) if pk else None
    fields = config["create_fields"] if is_create else config["edit_fields"]
    form_class = forms.modelform_factory(model, fields=fields)
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{config['label']} record saved.")
            return redirect("dashboard:database_table_list", model_key=model_key)
    return render(
        request,
        "database_management/table_form.html",
        {
            "entry": entry,
            "config": config,
            "model_key": model_key,
            "form": form,
            "is_create": is_create,
        },
    )


@database_management_required
@require_POST
def database_table_delete(request, model_key, pk):
    if model_key not in MODEL_CONFIG:
        raise PermissionDenied
    entry = _approved_entry(model_key)
    config = MODEL_CONFIG[model_key]
    if not entry or not config["allow_delete"]:
        raise PermissionDenied
    model = get_model_for_key(model_key)
    record = get_object_or_404(model, pk=pk)
    record_name = str(record)
    try:
        record.delete()
    except ProtectedError:
        messages.error(request, f"{config['label']} record could not be deleted.")
        return redirect("dashboard:database_table_list", model_key=model_key)
    messages.success(request, f"{config['label']} record \"{record_name}\" was deleted.")
    return redirect("dashboard:database_table_list", model_key=model_key)


@database_management_required
def database_table_detail(request, model_key, pk):
    if model_key not in MODEL_CONFIG:
        raise PermissionDenied
    config = MODEL_CONFIG[model_key]
    if not config["allow_view"]:
        raise PermissionDenied
    entry = _approved_entry(model_key)
    if not entry:
        raise PermissionDenied
    model = get_model_for_key(model_key)
    record_queryset = model.objects.all()
    if config.get("select_related"):
        record_queryset = record_queryset.select_related(*config["select_related"])
    record = get_object_or_404(record_queryset, pk=pk)
    return render(
        request,
        "database_management/table_detail.html",
        {
            "entry": entry,
            "config": config,
            "model_key": model_key,
            "record": record,
        },
    )


@login_required
def protected_organization_delete(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied
    model_key = "core.PBSOrganization"
    config = MODEL_CONFIG[model_key]
    entry = _approved_entry(model_key)
    if not entry or not config["allow_superuser_delete"]:
        raise PermissionDenied
    organization = get_object_or_404(PBSOrganization, pk=pk)
    if request.method == "POST":
        name = organization.name
        try:
            organization.delete()
        except ProtectedError:
            messages.error(
                request,
                "This organization cannot be deleted while it has protected headquarters or area-office records.",
            )
        else:
            messages.success(request, f"PBS organization {name} was permanently deleted.")
            return redirect("dashboard:database_table_list", model_key=model_key)
    return render(
        request,
        "database_management/protected_organization_delete.html",
        {"organization": organization},
    )


@login_required
def protected_headquarters_delete(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied
    model_key = "core.Headquarters"
    config = MODEL_CONFIG[model_key]
    entry = _approved_entry(model_key)
    if not entry or not config["allow_superuser_delete"]:
        raise PermissionDenied
    headquarters = get_object_or_404(
        Headquarters.objects.select_related("organization"),
        pk=pk,
    )
    if request.method == "POST":
        name = headquarters.name
        try:
            headquarters.delete()
        except ProtectedError:
            messages.error(
                request,
                "This headquarters cannot be deleted while area offices depend on it.",
            )
        else:
            messages.success(request, f"Headquarters {name} was permanently deleted.")
            return redirect("dashboard:database_table_list", model_key=model_key)
    return render(
        request,
        "database_management/protected_headquarters_delete.html",
        {"headquarters": headquarters},
    )
