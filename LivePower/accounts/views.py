from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .decorators import registration_review_required, role_required
from .forms import LoginForm, RegistrationRequestForm, UserCreateForm, UserUpdateForm
from .models import RegistrationRequest, User
from .roles import ROLE_DASHBOARD_URLS


class CommonLoginView(LoginView):
    template_name = "accounts/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return reverse(ROLE_DASHBOARD_URLS[self.request.user.role])


@login_required
def profile(request):
    return render(request, "accounts/profile.html")


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def user_list(request):
    users = User.objects.order_by("username")
    return render(request, "accounts/user_list.html", {"users": users})


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def user_create(request):
    form = UserCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "User account created.")
        return redirect("accounts:user_list")
    return render(request, "accounts/user_form.html", {"form": form, "is_create": True})


@role_required(User.Role.SYSTEM_ADMINISTRATOR)
def user_update(request, pk):
    user = get_object_or_404(User, pk=pk)
    form = UserUpdateForm(
        request.POST or None,
        instance=user,
        current_user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "User account updated.")
        return redirect("accounts:user_list")
    return render(
        request,
        "accounts/user_form.html",
        {"form": form, "is_create": False, "managed_user": user},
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
                "Your registration request has been submitted successfully. "
                "Please wait for administrator approval.",
            )
            return redirect("accounts:register")
    return render(request, "accounts/register.html", {"form": form})


@registration_review_required
def registration_request_list(request):
    registration_requests = RegistrationRequest.objects.defer(
        "password_digest"
    ).order_by("-created_at")
    return render(
        request,
        "accounts/registration_requests.html",
        {"registration_requests": registration_requests},
    )


@registration_review_required
def registration_request_detail(request, pk):
    registration = get_object_or_404(
        RegistrationRequest.objects.defer("password_digest"),
        pk=pk,
    )
    return render(
        request,
        "accounts/registration_request_detail.html",
        {"registration": registration},
    )


@registration_review_required
@require_POST
def approve_registration_request(request, pk):
    try:
        with transaction.atomic():
            registration = get_object_or_404(
                RegistrationRequest.objects.select_for_update(),
                pk=pk,
            )
            if registration.status != RegistrationRequest.Status.PENDING:
                messages.info(request, "This registration request has already been reviewed.")
            elif User.objects.filter(
                username__iexact=registration.username
            ).exists() or User.objects.filter(email__iexact=registration.email).exists():
                messages.error(
                    request,
                    "This request cannot be approved because an account already uses "
                    "its username or email address.",
                )
            else:
                name_parts = registration.full_name.split(maxsplit=1)
                user = User(
                    username=registration.username,
                    email=registration.email,
                    first_name=name_parts[0] if name_parts else "",
                    last_name=name_parts[1] if len(name_parts) > 1 else "",
                    role=registration.requested_role,
                    is_active=True,
                )
                user.password = registration.password_digest
                user.save()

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
                    f"Registration request for {registration.username} was approved.",
                )
    except IntegrityError:
        messages.error(
            request,
            "This request could not be approved because its username or email is "
            "already in use.",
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
            registration.status = RegistrationRequest.Status.REJECTED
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
                f"Registration request for {registration.username} was rejected.",
            )
    return redirect("accounts:registration_request_list")
