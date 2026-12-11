from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.models import AreaOffice, Feeder, Headquarters

from .decorators import registration_review_required, role_required
from .forms import (
    ConsumerApprovalForm,
    ConsumerManageForm,
    ConsumerRejectionForm,
    LoginForm,
    PromotionForm,
    PromotionHistoryFilterForm,
    RegistrationRequestForm,
    UserCreateForm,
    UserUpdateForm,
)
from .models import (
    ConsumerProfile,
    EMPLOYEE_DESIGNATION_CHOICES,
    PROFILE_EMPLOYEE_ROLES,
    PromotionHistory,
    RegistrationRequest,
    User,
    assign_consumer_feeder,
    change_employee_designation,
)
from .roles import ROLE_DASHBOARD_URLS


class CommonLoginView(LoginView):
    template_name = "accounts/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return reverse(ROLE_DASHBOARD_URLS[self.request.user.role])


@login_required
def profile(request):
    promotion_history = request.user.promotion_history.select_related(
        "recorded_by"
    )
    consumer_profile = (
        ConsumerProfile.objects.select_related(
            "headquarters__organization",
            "area_office",
            "feeder__substation",
        )
        .filter(user=request.user)
        .first()
        if request.user.role == User.Role.ELECTRICITY_CONSUMER
        else None
    )
    return render(
        request,
        "accounts/profile.html",
        {
            "promotion_history": promotion_history,
            "consumer_profile": consumer_profile,
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def user_list(request):
    users = (
        User.objects.exclude(role=User.Role.ELECTRICITY_CONSUMER)
        .select_related("employee_profile")
        .order_by("username")
    )
    legacy_designation_count = User.objects.filter(
        role=User.Role.DESIGNATION_REVIEW_REQUIRED,
    ).count()
    return render(
        request,
        "accounts/user_list.html",
        {
            "users": users,
            "legacy_designation_count": legacy_designation_count,
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def user_create(request):
    form = UserCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            employee = form.save()
            PromotionHistory.objects.create(
                employee=employee,
                previous_designation="",
                new_designation=employee.role,
                previous_employee_id="",
                new_employee_id=employee.employee_id,
                effective_date=timezone.localdate(),
                recorded_by=request.user,
                remarks="Initial employee designation.",
            )
        messages.success(
            request,
            f"Employee account created for {employee.username} "
            f"({employee.get_role_display()}) with Employee/User ID "
            f"{employee.employee_id}.",
        )
        return redirect("accounts:user_list")
    return render(request, "accounts/user_form.html", {"form": form, "is_create": True})


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def user_update(request, pk):
    user = get_object_or_404(
        User.objects.exclude(role=User.Role.ELECTRICITY_CONSUMER),
        pk=pk,
    )
    form = UserUpdateForm(
        request.POST or None,
        instance=user,
        current_user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "User account updated.")
        return redirect("accounts:user_list")
    promotion_history = user.promotion_history.select_related("recorded_by")
    legacy_identifier = user.legacy_employee_identifiers.first()
    return render(
        request,
        "accounts/user_form.html",
        {
            "form": form,
            "is_create": False,
            "managed_user": user,
            "promotion_history": promotion_history,
            "legacy_identifier": legacy_identifier,
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def employee_promote(request, pk):
    employee = get_object_or_404(
        User.objects.exclude(
            role__in=(User.Role.SYSTEM_ADMINISTRATOR, User.Role.ELECTRICITY_CONSUMER)
        ),
        pk=pk,
    )
    form = PromotionForm(
        request.POST or None,
        employee=employee,
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                employee = User.objects.select_for_update().get(pk=employee.pk)
                previous_designation = employee.get_role_display()
                previous_employee_id = employee.employee_id
                new_designation = form.cleaned_data["designation"]
                employee = change_employee_designation(
                    employee.pk,
                    new_designation,
                )
                PromotionHistory.objects.create(
                    employee=employee,
                    previous_designation=previous_designation,
                    new_designation=new_designation,
                    previous_employee_id=previous_employee_id,
                    new_employee_id=employee.employee_id,
                    effective_date=form.cleaned_data["effective_date"],
                    recorded_by=request.user,
                    remarks=form.cleaned_data["remarks"],
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request,
                f"{employee.get_full_name() or employee.username} was promoted to "
                f"{employee.get_role_display()}.",
            )
            if not employee.is_active:
                messages.info(
                    request,
                    "This account is currently inactive. Activate it in User "
                    "Management and review its Area Office assignments if access "
                    "should be restored.",
                )
            return redirect("accounts:employee_promotion_history", pk=employee.pk)
    return render(
        request,
        "accounts/promotion_form.html",
        {"form": form, "employee": employee},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def employee_promotion_history(request, pk):
    employee = get_object_or_404(User, pk=pk)
    records = employee.promotion_history.select_related("recorded_by")
    return render(
        request,
        "accounts/promotion_history.html",
        {"employee": employee, "records": records},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def promotion_history(request):
    form = PromotionHistoryFilterForm(request.GET or None)
    filters = form.cleaned_data if form.is_valid() else {}
    records = PromotionHistory.objects.select_related("employee", "recorded_by")
    employee_search = filters.get("employee", "").strip()
    if employee_search:
        for term in employee_search.split():
            records = records.filter(
                Q(employee__username__icontains=term)
                | Q(employee__first_name__icontains=term)
                | Q(employee__last_name__icontains=term)
                | Q(employee__employee_id__icontains=term)
            )
    designation = filters.get("designation")
    if designation:
        designation_label = User.Role(designation).label
        records = records.filter(
            Q(new_designation=designation)
            | Q(previous_designation=designation_label)
        )
    if filters.get("date_from"):
        records = records.filter(effective_date__gte=filters["date_from"])
    if filters.get("date_to"):
        records = records.filter(effective_date__lte=filters["date_to"])
    return render(
        request,
        "accounts/promotion_history.html",
        {"form": form, "records": records},
    )


@require_GET
def register_area_office_options(request):
    raw_hq = request.GET.get("headquarters_id", "")
    hq_id = int(raw_hq) if raw_hq.isdecimal() else None
    if not hq_id or not Headquarters.objects.filter(
        pk=hq_id,
        is_active=True,
        organization__is_active=True,
    ).exists():
        return JsonResponse(
            {
                "options": [],
                "message": "Select an active Headquarters to view its Area Offices.",
            }
        )
    offices = AreaOffice.objects.filter(
        headquarters_id=hq_id,
        is_active=True,
        headquarters__is_active=True,
        headquarters__organization__is_active=True,
    ).order_by("code")
    options = [
        {"id": office.pk, "text": f"{office.name} ({office.code})"}
        for office in offices
    ]
    return JsonResponse(
        {
            "options": options,
            "message": "" if options else "No active Area Offices are available for this Headquarters.",
        }
    )


def register(request):
    form = RegistrationRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
        except IntegrityError:
            form.add_error(
                None,
                "A pending request for this username or email address already exists.",
            )
        else:
            messages.success(
                request,
                "Your consumer registration request has been submitted successfully. "
                "Your application is awaiting administrator approval.",
            )
            return redirect("accounts:register")
    return render(
        request,
        "accounts/register.html",
        {
            "form": form,
            "area_office_options_url": reverse("accounts:register_area_office_options"),
        },
    )


@registration_review_required
def registration_request_list(request):
    registration_requests = (
        RegistrationRequest.objects.defer("password_digest")
        .select_related("headquarters__organization", "area_office")
        .order_by("-created_at")
    )
    return render(
        request,
        "accounts/registration_requests.html",
        {
            "registration_requests": registration_requests,
            "category_choices": RegistrationRequest.ConsumerCategory.choices,
        },
    )


@registration_review_required
def registration_request_detail(request, pk):
    registration = get_object_or_404(
        RegistrationRequest.objects.defer("password_digest").select_related(
            "headquarters__organization",
            "area_office",
            "reviewed_by",
        ),
        pk=pk,
    )
    approval_form = (
        ConsumerApprovalForm(
            area_office=registration.area_office,
            registration=registration,
        )
        if registration.status == RegistrationRequest.Status.PENDING
        and registration.is_consumer_request
        else None
    )
    rejection_form = (
        ConsumerRejectionForm()
        if registration.status == RegistrationRequest.Status.PENDING
        else None
    )
    return render(
        request,
        "accounts/registration_request_detail.html",
        {
            "registration": registration,
            "approval_form": approval_form,
            "rejection_form": rejection_form,
        },
    )


@registration_review_required
@require_POST
def approve_registration_request(request, pk):
    try:
        with transaction.atomic():
            registration = get_object_or_404(
                RegistrationRequest.objects.select_for_update().select_related(
                    "headquarters__organization",
                    "area_office",
                ),
                pk=pk,
            )
            if registration.status != RegistrationRequest.Status.PENDING:
                messages.info(request, "This registration request has already been reviewed.")
                return redirect("accounts:registration_request_list")
            if not registration.is_consumer_request:
                messages.error(
                    request,
                    "Employee registration requests can no longer be approved. "
                    "Create employee accounts from Employee Management instead.",
                )
                return redirect("accounts:registration_request_list")
            if registration.area_office is None or registration.headquarters is None:
                messages.error(
                    request,
                    "This request does not specify a Headquarters and Area Office.",
                )
                return redirect("accounts:registration_request_detail", pk=registration.pk)

            approval_form = ConsumerApprovalForm(
                request.POST,
                area_office=registration.area_office,
                registration=registration,
            )
            if not approval_form.is_valid():
                rejection_form = ConsumerRejectionForm()
                messages.error(
                    request,
                    "Review the consumer category, connection type, sanctioned load (kW), "
                    "and active Feeder before approving.",
                )
                return render(
                    request,
                    "accounts/registration_request_detail.html",
                    {
                        "registration": registration,
                        "approval_form": approval_form,
                        "rejection_form": rejection_form,
                    },
                    status=400,
                )

            if (
                User.objects.filter(username__iexact=registration.username).exists()
                or User.objects.filter(email__iexact=registration.email).exists()
                or ConsumerProfile.objects.filter(mobile_number=registration.phone_number).exists()
            ):
                messages.error(
                    request,
                    "This request cannot be approved because an account already uses "
                    "its username, email address, or mobile number.",
                )
                return redirect("accounts:registration_request_detail", pk=registration.pk)

            feeder = approval_form.cleaned_data["feeder"]
            name_parts = registration.full_name.split(maxsplit=1)
            user = User(
                username=registration.username,
                email=registration.email,
                first_name=name_parts[0] if name_parts else "",
                last_name=name_parts[1] if len(name_parts) > 1 else "",
                mobile_number=registration.phone_number,
                address=registration.address,
                role=User.Role.ELECTRICITY_CONSUMER,
                is_active=True,
            )
            user.password = registration.password_digest
            user.save()

            consumer_profile = ConsumerProfile.objects.create(
                user=user,
                consumer_category=approval_form.cleaned_data["consumer_category"],
                connection_type=approval_form.cleaned_data["connection_type"],
                requested_load_kw=registration.requested_load_kw,
                sanctioned_load_kw=approval_form.cleaned_data["sanctioned_load_kw"],
                application_remarks=registration.application_remarks or registration.reason,
                headquarters=registration.headquarters,
                area_office=registration.area_office,
                mobile_number=registration.phone_number,
                full_address=registration.address,
                village_locality=registration.village_locality,
                post_office=registration.post_office,
                postal_code=registration.postal_code,
                application_status=ConsumerProfile.ApplicationStatus.PENDING,
                reviewed_by=request.user,
                reviewed_at=timezone.now(),
            )
            assign_consumer_feeder(
                consumer_profile,
                registration.area_office,
                feeder,
                actor=request.user,
                remarks="Initial feeder assignment upon consumer registration approval.",
            )

            registration.status = RegistrationRequest.Status.APPROVED
            registration.reviewed_at = timezone.now()
            registration.reviewed_by = request.user
            registration.password_digest = ""
            registration.save(
                update_fields=(
                    "status",
                    "reviewed_at",
                    "reviewed_by",
                    "password_digest",
                )
            )
            messages.success(
                request,
                f"Consumer request for {registration.username} was approved. "
                f"Official Consumer Number: {consumer_profile.consumer_number}.",
            )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
        return redirect("accounts:registration_request_detail", pk=pk)
    except IntegrityError:
        messages.error(
            request,
            "This request could not be approved because its username, email, or "
            "mobile number is already in use.",
        )
    return redirect("accounts:registration_request_list")


@registration_review_required
@require_POST
def reject_registration_request(request, pk):
    with transaction.atomic():
        registration = get_object_or_404(
            RegistrationRequest.objects.select_for_update(),
            pk=pk,
        )
        if registration.status != RegistrationRequest.Status.PENDING:
            messages.info(request, "This registration request has already been reviewed.")
        else:
            rejection_form = ConsumerRejectionForm(request.POST)
            if not rejection_form.is_valid():
                messages.error(
                    request,
                    "Provide a rejection reason before rejecting the application.",
                )
                return redirect("accounts:registration_request_detail", pk=registration.pk)
            registration.status = RegistrationRequest.Status.REJECTED
            registration.rejection_reason = rejection_form.cleaned_data["rejection_reason"]
            registration.reviewed_at = timezone.now()
            registration.reviewed_by = request.user
            registration.password_digest = ""
            registration.save(
                update_fields=(
                    "status",
                    "rejection_reason",
                    "reviewed_at",
                    "reviewed_by",
                    "password_digest",
                )
            )
            messages.success(
                request,
                f"Registration request for {registration.username} was rejected.",
            )
    return redirect("accounts:registration_request_list")


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def consumer_list(request):
    consumers = ConsumerProfile.objects.select_related(
        "user",
        "headquarters__organization",
        "area_office",
        "feeder__substation",
    ).order_by("-created_at", "pk")

    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "").strip()
    category = request.GET.get("category", "").strip()
    if search:
        for term in search.split():
            consumers = consumers.filter(
                Q(consumer_number__icontains=term)
                | Q(user__username__icontains=term)
                | Q(user__first_name__icontains=term)
                | Q(user__last_name__icontains=term)
                | Q(user__email__icontains=term)
                | Q(mobile_number__icontains=term)
                | Q(area_office__name__icontains=term)
                | Q(area_office__code__icontains=term)
                | Q(feeder__name__icontains=term)
                | Q(feeder__code__icontains=term)
            )
    if status in dict(ConsumerProfile.ApplicationStatus.choices):
        consumers = consumers.filter(application_status=status)
    if category in dict(ConsumerProfile.ConsumerCategory.choices):
        consumers = consumers.filter(consumer_category=category)

    pending_requests = (
        RegistrationRequest.objects.defer("password_digest")
        .filter(
            requested_role=User.Role.ELECTRICITY_CONSUMER,
            status=RegistrationRequest.Status.PENDING,
        )
        .select_related("headquarters__organization", "area_office")
        .order_by("-created_at")
    )
    rejected_requests = (
        RegistrationRequest.objects.defer("password_digest")
        .filter(
            requested_role=User.Role.ELECTRICITY_CONSUMER,
            status=RegistrationRequest.Status.REJECTED,
        )
        .select_related("headquarters__organization", "area_office", "reviewed_by")
        .order_by("-reviewed_at", "-created_at")
    )

    page = Paginator(consumers, 20).get_page(request.GET.get("page"))
    query_params = request.GET.copy()
    query_params.pop("page", None)
    return render(
        request,
        "accounts/consumer_list.html",
        {
            "consumers": page,
            "search": search,
            "status": status,
            "status_choices": ConsumerProfile.ApplicationStatus.choices,
            "category": category,
            "category_choices": ConsumerProfile.ConsumerCategory.choices,
            "pagination_query": query_params.urlencode(),
            "pending_requests": pending_requests,
            "rejected_requests": rejected_requests,
            "counts": {
                "total": ConsumerProfile.objects.count(),
                "approved": ConsumerProfile.objects.filter(
                    application_status=ConsumerProfile.ApplicationStatus.APPROVED
                ).count(),
                "migration_review": ConsumerProfile.objects.filter(
                    application_status=ConsumerProfile.ApplicationStatus.MIGRATION_REVIEW
                ).count(),
                "pending_requests": pending_requests.count(),
                "rejected_requests": rejected_requests.count(),
            },
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def consumer_detail(request, pk):
    consumer = get_object_or_404(
        ConsumerProfile.objects.select_related(
            "user",
            "headquarters__organization",
            "area_office",
            "feeder__substation",
            "reviewed_by",
        ),
        pk=pk,
    )
    assignment_history = consumer.assignment_history.select_related(
        "area_office",
        "feeder__substation",
        "assigned_by",
    )
    return render(
        request,
        "accounts/consumer_detail.html",
        {"consumer": consumer, "assignment_history": assignment_history},
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def consumer_update(request, pk):
    consumer = get_object_or_404(
        ConsumerProfile.objects.select_related(
            "user",
            "headquarters__organization",
            "area_office",
            "feeder__substation",
        ),
        pk=pk,
    )
    form = ConsumerManageForm(request.POST or None, consumer_profile=consumer)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = consumer.user
                user.first_name = form.cleaned_data["first_name"]
                user.last_name = form.cleaned_data["last_name"]
                user.email = form.cleaned_data["email"]
                user.mobile_number = form.cleaned_data["mobile_number"]
                user.address = form.cleaned_data["full_address"]
                user.is_active = form.cleaned_data["is_active"]
                user.save()

                consumer.mobile_number = form.cleaned_data["mobile_number"]
                consumer.consumer_category = form.cleaned_data["consumer_category"]
                consumer.connection_type = form.cleaned_data["connection_type"]
                consumer.sanctioned_load_kw = form.cleaned_data["sanctioned_load_kw"]
                consumer.application_remarks = form.cleaned_data["application_remarks"]
                consumer.full_address = form.cleaned_data["full_address"]
                consumer.village_locality = form.cleaned_data["village_locality"]
                consumer.post_office = form.cleaned_data["post_office"]
                consumer.postal_code = form.cleaned_data["postal_code"]
                consumer.device_identifier = form.cleaned_data["device_identifier"] or None
                selected_hq = form.cleaned_data["headquarters"]
                selected_office = form.cleaned_data["area_office"]
                selected_feeder = form.cleaned_data["feeder"]
                if selected_office is not None and selected_feeder is not None:
                    consumer.save()
                    feeder_changed = (
                        consumer.feeder_id != selected_feeder.pk
                        or consumer.area_office_id != selected_office.pk
                    )
                    if feeder_changed or not consumer.consumer_number:
                        assign_consumer_feeder(
                            consumer,
                            selected_office,
                            selected_feeder,
                            actor=request.user,
                            remarks="Updated via Consumer Management.",
                        )
                else:
                    consumer.headquarters = selected_hq
                    consumer.area_office = selected_office
                    consumer.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Consumer record updated.")
            return redirect("accounts:consumer_detail", pk=consumer.pk)

    return render(
        request,
        "accounts/consumer_form.html",
        {
            "form": form,
            "consumer": consumer,
            "area_office_options_url": reverse("accounts:register_area_office_options"),
            "feeder_options_url": reverse("accounts:consumer_feeder_options"),
        },
    )


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
@require_GET
def consumer_feeder_options(request):
    raw_office = request.GET.get("area_office_id", "")
    office_id = int(raw_office) if raw_office.isdecimal() else None
    if not office_id or not AreaOffice.objects.filter(
        pk=office_id,
        is_active=True,
        headquarters__is_active=True,
        headquarters__organization__is_active=True,
    ).exists():
        return JsonResponse(
            {
                "options": [],
                "message": "Select an active Area Office to view its Feeders.",
            }
        )
    feeders = (
        Feeder.objects.filter(
            substation__area_office_id=office_id,
            substation__is_active=True,
            substation__area_office__is_active=True,
            is_active=True,
        )
        .select_related("substation")
        .order_by("code")
    )
    options = [
        {
            "id": feeder.pk,
            "text": f"{feeder.name} ({feeder.code}) — {feeder.substation.name}",
        }
        for feeder in feeders
    ]
    return JsonResponse(
        {
            "options": options,
            "message": "" if options else "No active Feeders are available for this Area Office.",
        }
    )
