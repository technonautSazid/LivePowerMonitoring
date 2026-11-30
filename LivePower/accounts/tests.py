from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase
from django.urls import reverse

from .admin import CustomUserAdmin
from .forms import RegistrationRequestForm
from .models import RegistrationRequest
from .roles import ROLE_DASHBOARD_URLS


User = get_user_model()
TEST_PASSWORD = "StrongTemp!482"


class AuthenticationAndRoleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="system-admin",
            email="admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        permission = Permission.objects.get(codename="review_registration_request")
        cls.admin.user_permissions.add(permission)

    def test_each_role_logs_in_to_its_own_dashboard(self):
        for index, (role, dashboard_name) in enumerate(ROLE_DASHBOARD_URLS.items()):
            user = User.objects.create_user(
                username=f"role-user-{index}",
                password=TEST_PASSWORD,
                role=role,
            )
            response = self.client.post(
                reverse("accounts:login"),
                {
                    "username": user.username,
                    "password": TEST_PASSWORD,
                    "role": role,
                },
            )
            self.assertRedirects(response, reverse(dashboard_name), fetch_redirect_response=False)
            dashboard_response = self.client.get(response.url)
            self.assertEqual(dashboard_response.status_code, 200)
            self.assertContains(dashboard_response, user.get_role_display())
            self.assertContains(dashboard_response, "No data available")
            self.client.post(reverse("accounts:logout"))

    def test_inactive_account_cannot_log_in_and_gets_clear_message(self):
        User.objects.create_user(
            username="inactive-user",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
            is_active=False,
        )

        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "inactive-user",
                "password": TEST_PASSWORD,
                "role": User.Role.ELECTRICITY_CONSUMER,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This account is inactive.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_rejects_a_selected_role_that_does_not_match(self):
        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": self.admin.username,
                "password": TEST_PASSWORD,
                "role": User.Role.AGM_DGM,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The selected role does not match")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_invalid_credentials_are_rejected(self):
        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": self.admin.username,
                "password": "incorrect",
                "role": User.Role.SYSTEM_ADMINISTRATOR,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please enter a correct username and password.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_only_administrator_can_create_users_and_password_is_hashed(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "new-engineer",
                "email": "engineer@example.com",
                "password": TEST_PASSWORD,
                "role": User.Role.ELECTRICAL_ENGINEER,
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("accounts:user_list"))
        user = User.objects.get(username="new-engineer")
        self.assertEqual(user.role, User.Role.ELECTRICAL_ENGINEER)
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password(TEST_PASSWORD))
        self.assertNotEqual(user.password, TEST_PASSWORD)

    def test_created_system_administrator_receives_request_review_permission(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "second-admin",
                "email": "second-admin@example.com",
                "password": TEST_PASSWORD,
                "role": User.Role.SYSTEM_ADMINISTRATOR,
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("accounts:user_list"))
        user = User.objects.get(username="second-admin")
        self.assertTrue(user.has_perm("accounts.review_registration_request"))

    def test_administrator_can_activate_and_deactivate_accounts(self):
        user = User.objects.create_user(
            username="managed-user",
            email="managed@example.com",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
            is_active=False,
        )
        self.client.force_login(self.admin)
        url = reverse("accounts:user_update", args=(user.pk,))
        user_data = {
            "username": user.username,
            "email": user.email,
            "first_name": "",
            "last_name": "",
            "role": User.Role.ELECTRICAL_ENGINEER,
        }

        activate_response = self.client.post(url, {**user_data, "is_active": "on"})
        self.assertRedirects(activate_response, reverse("accounts:user_list"))
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(user.role, User.Role.ELECTRICAL_ENGINEER)

        deactivate_response = self.client.post(url, user_data)
        self.assertRedirects(deactivate_response, reverse("accounts:user_list"))
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_createsuperuser_receives_system_administrator_role(self):
        superuser = User.objects.create_superuser(
            username="bootstrap-admin",
            email="bootstrap@example.com",
            password=TEST_PASSWORD,
        )

        self.assertEqual(superuser.role, User.Role.SYSTEM_ADMINISTRATOR)
        self.assertTrue(superuser.is_staff)
        self.assertTrue(superuser.is_superuser)

    def test_non_administrator_cannot_manage_users_or_other_dashboards(self):
        consumer = User.objects.create_user(
            username="consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        self.client.force_login(consumer)

        self.assertEqual(
            self.client.get(reverse("accounts:user_list")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("dashboard:admin")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("dashboard:reports")).status_code,
            403,
        )

    def test_unauthenticated_users_are_redirected_from_protected_pages(self):
        response = self.client.get(reverse("dashboard:consumer"))

        self.assertRedirects(
            response,
            f"{reverse('accounts:login')}?next={reverse('dashboard:consumer')}",
            fetch_redirect_response=False,
        )

    def test_allowed_placeholder_page_loads_and_is_a_placeholder(self):
        consumer = User.objects.create_user(
            username="consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        self.client.force_login(consumer)

        response = self.client.get(reverse("dashboard:billing"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This module is under development.")

    def test_sidebar_only_shows_role_authorized_modules(self):
        consumer = User.objects.create_user(
            username="consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        self.client.force_login(consumer)

        response = self.client.get(reverse("dashboard:consumer"))

        self.assertContains(response, "Customer Complaints")
        self.assertContains(response, "Billing &amp; Payments")
        self.assertNotContains(response, "Substation Management")
        self.assertNotContains(response, "User Management")

    def test_user_management_renders_search_and_role_status_filters(self):
        self.client.force_login(self.admin)

        response = self.client.get(reverse("accounts:user_list"))

        self.assertContains(response, 'id="userSearch"')
        self.assertContains(response, 'id="roleFilter"')
        self.assertContains(response, 'id="statusFilter"')

    def test_logout_ends_the_authenticated_session(self):
        self.client.force_login(self.admin)

        response = self.client.post(reverse("accounts:logout"))

        self.assertRedirects(
            response,
            reverse("accounts:login"),
            fetch_redirect_response=False,
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_system_administrator_cannot_change_own_role(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:user_update", args=(self.admin.pk,)),
            {
                "username": self.admin.username,
                "email": self.admin.email,
                "first_name": "",
                "last_name": "",
                "role": User.Role.ELECTRICITY_CONSUMER,
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("accounts:user_list"))
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, User.Role.SYSTEM_ADMINISTRATOR)

    def test_django_admin_makes_own_role_read_only(self):
        request = RequestFactory().get("/admin/accounts/user/")
        request.user = self.admin
        model_admin = CustomUserAdmin(User, admin.site)

        self.assertIn("role", model_admin.get_readonly_fields(request, self.admin))


class RegistrationRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="request-admin",
            email="request-admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        permission = Permission.objects.get(codename="review_registration_request")
        cls.admin.user_permissions.add(permission)

    def registration_data(self, **overrides):
        data = {
            "full_name": "Applicant Example",
            "username": "applicant",
            "email": "applicant@example.com",
            "phone_number": "+1 (604) 555-0182",
            "requested_role": User.Role.AGM_DGM,
            "password": TEST_PASSWORD,
            "confirm_password": TEST_PASSWORD,
            "address": "123 Utility Road",
            "reason": "I need access to the management dashboard.",
        }
        return {**data, **overrides}

    def create_request(self, **overrides):
        form = RegistrationRequestForm(data=self.registration_data(**overrides))
        self.assertTrue(form.is_valid(), form.errors)
        return form.save()

    def test_registration_page_is_public_and_submission_stays_pending(self):
        page = self.client.get(reverse("accounts:register"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Request an account")

        response = self.client.post(
            reverse("accounts:register"),
            self.registration_data(),
            follow=True,
        )

        self.assertContains(
            response,
            "Your registration request has been submitted successfully. "
            "Please wait for administrator approval.",
        )
        registration = RegistrationRequest.objects.get(username="applicant")
        self.assertEqual(registration.status, RegistrationRequest.Status.PENDING)
        self.assertTrue(check_password(TEST_PASSWORD, registration.password_digest))
        self.assertNotEqual(registration.password_digest, TEST_PASSWORD)
        self.assertFalse(User.objects.filter(username="applicant").exists())

    def test_invalid_password_confirmation_and_public_admin_role_are_rejected(self):
        mismatch_response = self.client.post(
            reverse("accounts:register"),
            self.registration_data(confirm_password="DifferentTemp!849"),
        )
        self.assertEqual(mismatch_response.status_code, 200)
        self.assertContains(mismatch_response, "The passwords do not match.")

        admin_role_response = self.client.post(
            reverse("accounts:register"),
            self.registration_data(
                username="attempted-admin",
                email="attempted-admin@example.com",
                requested_role=User.Role.SYSTEM_ADMINISTRATOR,
            ),
        )
        self.assertEqual(admin_role_response.status_code, 200)
        self.assertFalse(
            RegistrationRequest.objects.filter(username="attempted-admin").exists()
        )
        self.assertFalse(User.objects.filter(username="attempted-admin").exists())

    def test_duplicate_pending_username_and_email_are_rejected(self):
        self.create_request()

        duplicate_username = self.client.post(
            reverse("accounts:register"),
            self.registration_data(email="another@example.com"),
        )
        self.assertContains(
            duplicate_username,
            "A request for this username is already pending.",
        )

        duplicate_email = self.client.post(
            reverse("accounts:register"),
            self.registration_data(
                username="another-applicant",
                full_name="Another Applicant",
            ),
        )
        self.assertContains(
            duplicate_email,
            "A request for this email address is already pending.",
        )
        self.assertEqual(RegistrationRequest.objects.count(), 1)

    def test_existing_user_username_and_email_cannot_be_requested_again(self):
        User.objects.create_user(
            username="existing-account",
            email="existing@example.com",
            password=TEST_PASSWORD,
        )

        duplicate_username = self.client.post(
            reverse("accounts:register"),
            self.registration_data(
                username="existing-account",
                email="different@example.com",
            ),
        )
        self.assertContains(
            duplicate_username,
            "An account already uses this username.",
        )

        duplicate_email = self.client.post(
            reverse("accounts:register"),
            self.registration_data(
                username="new-account",
                email="existing@example.com",
            ),
        )
        self.assertContains(
            duplicate_email,
            "An account already uses this email address.",
        )
        self.assertEqual(RegistrationRequest.objects.count(), 0)

    def test_pending_request_cannot_log_in(self):
        self.create_request()

        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "applicant",
                "password": TEST_PASSWORD,
                "role": User.Role.AGM_DGM,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "pending administrator approval")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_administrator_approval_creates_user_and_enables_role_login(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:approve_registration_request", args=(registration.pk,))
        )

        self.assertRedirects(response, reverse("accounts:registration_request_list"))
        registration.refresh_from_db()
        self.assertEqual(registration.status, RegistrationRequest.Status.APPROVED)
        self.assertEqual(registration.password_digest, "")
        user = User.objects.get(username="applicant")
        self.assertEqual(user.role, User.Role.AGM_DGM)
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password(TEST_PASSWORD))

        self.client.logout()
        login_response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "applicant",
                "password": TEST_PASSWORD,
                "role": User.Role.AGM_DGM,
            },
        )
        self.assertRedirects(
            login_response,
            reverse(ROLE_DASHBOARD_URLS[User.Role.AGM_DGM]),
            fetch_redirect_response=False,
        )

    def test_administrator_rejection_retains_request_without_creating_user(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:reject_registration_request", args=(registration.pk,))
        )

        self.assertRedirects(response, reverse("accounts:registration_request_list"))
        registration.refresh_from_db()
        self.assertEqual(registration.status, RegistrationRequest.Status.REJECTED)
        self.assertEqual(registration.password_digest, "")
        self.assertFalse(User.objects.filter(username="applicant").exists())

        self.client.logout()
        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "applicant",
                "password": TEST_PASSWORD,
                "role": User.Role.AGM_DGM,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_non_administrator_and_admin_without_review_permission_are_forbidden(self):
        registration = self.create_request()
        consumer = User.objects.create_user(
            username="request-consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        self.client.force_login(consumer)
        self.assertEqual(
            self.client.get(reverse("accounts:registration_request_list")).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("accounts:approve_registration_request", args=(registration.pk,))
            ).status_code,
            403,
        )

        unauthorized_admin = User.objects.create_user(
            username="unauthorized-admin",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        self.client.force_login(unauthorized_admin)
        self.assertEqual(
            self.client.get(reverse("accounts:registration_request_list")).status_code,
            403,
        )
        registration.refresh_from_db()
        self.assertEqual(registration.status, RegistrationRequest.Status.PENDING)

    def test_admin_dashboard_uses_database_request_counts(self):
        pending = self.create_request()
        approved = self.create_request(
            username="approved-applicant",
            email="approved@example.com",
        )
        rejected = self.create_request(
            username="rejected-applicant",
            email="rejected@example.com",
        )
        approved.status = RegistrationRequest.Status.APPROVED
        approved.save(update_fields=("status",))
        rejected.status = RegistrationRequest.Status.REJECTED
        rejected.save(update_fields=("status",))
        self.client.force_login(self.admin)

        response = self.client.get(reverse("dashboard:admin"))

        self.assertEqual(
            response.context["registration_request_counts"],
            {"total": 3, "pending": 1, "approved": 1, "rejected": 1},
        )
        self.assertContains(response, "Registration Requests")
        self.assertEqual(pending.status, RegistrationRequest.Status.PENDING)

    def test_administrator_can_view_request_without_exposing_password_hash(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("accounts:registration_request_detail", args=(registration.pk,))
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Applicant Example")
        self.assertContains(response, "I need access to the management dashboard.")
        self.assertNotContains(response, registration.password_digest)

    def test_request_queue_renders_filters_and_pending_actions(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.get(reverse("accounts:registration_request_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="registrationRequestSearch"')
        self.assertContains(response, 'id="registrationRoleFilter"')
        self.assertContains(response, 'id="registrationStatusFilter"')
        self.assertContains(response, "Approve")
        self.assertContains(response, "Reject")
        self.assertContains(response, registration.full_name)
