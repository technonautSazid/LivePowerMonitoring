from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AreaOffice, Feeder, Headquarters, PBSOrganization, Substation

from .admin import CustomUserAdmin
from .forms import RegistrationRequestForm, UserCreateForm
from .models import (
    ConsumerAssignmentHistory,
    ConsumerNumberSequence,
    ConsumerProfile,
    EmployeeIdSequence,
    EmployeeProfile,
    LegacyEmployeeIdentifier,
    PromotionHistory,
    RegistrationRequest,
    assign_consumer_feeder,
    resolve_consumer_by_device,
)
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
            if role == User.Role.SYSTEM_ADMINISTRATOR:
                self.assertContains(dashboard_response, "Live hierarchy data")
                self.assertContains(dashboard_response, "Substations")
                self.assertContains(dashboard_response, "0 active")
            else:
                self.assertContains(dashboard_response, "No data available")
            self.client.post(reverse("accounts:logout"))

    def test_agm_dgm_and_gm_have_equivalent_dashboard_and_module_access(self):
        manager_roles = (
            User.Role.ASSISTANT_GENERAL_MANAGER,
            User.Role.DEPUTY_GENERAL_MANAGER,
            User.Role.GENERAL_MANAGER,
        )
        expected_modules = None
        for index, role in enumerate(manager_roles):
            user = User.objects.create_user(
                username=f"management-{index}",
                password=TEST_PASSWORD,
                role=role,
            )
            self.client.force_login(user)
            dashboard = self.client.get(reverse("dashboard:agm"))
            self.assertEqual(dashboard.status_code, 200)
            modules = tuple(dashboard.context["navigation_modules"])
            if expected_modules is None:
                expected_modules = modules
            self.assertEqual(modules, expected_modules)
            for route_name in (
                "dashboard:assignment_home",
                "dashboard:substations",
                "dashboard:feeders",
                "dashboard:faults",
                "dashboard:maintenance",
                "dashboard:complaints",
                "dashboard:billing",
                "dashboard:notifications",
                "dashboard:reports",
                "dashboard:settings",
                "dashboard:hierarchy_headquarters_options",
            ):
                with self.subTest(role=role, route=route_name):
                    self.assertEqual(
                        self.client.get(reverse(route_name)).status_code,
                        200,
                    )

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
                "role": User.Role.DEPUTY_GENERAL_MANAGER,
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
                "first_name": "Nadia",
                "last_name": "Engineer",
                "email": "engineer@example.com",
                "mobile_number": "+8801712345678",
                "address": "Faridpur",
                "password": TEST_PASSWORD,
                "role": User.Role.ELECTRICAL_ENGINEER,
            },
        )

        self.assertRedirects(response, reverse("accounts:user_list"))
        user = User.objects.get(username="new-engineer")
        self.assertEqual(user.role, User.Role.ELECTRICAL_ENGINEER)
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password(TEST_PASSWORD))
        self.assertNotEqual(user.password, TEST_PASSWORD)

    def test_employee_edit_cannot_change_designation(self):
        employee = User.objects.create_user(
            username="second-admin",
            email="second-admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.MONITORING_TEAM,
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:user_update", args=(employee.pk,)),
            {
                "username": employee.username,
                "email": employee.email,
                "first_name": "",
                "last_name": "",
                "role": User.Role.SYSTEM_ADMINISTRATOR,
                "is_active": "on",
            },
        )

        self.assertRedirects(response, reverse("accounts:user_list"))
        user = User.objects.get(username="second-admin")
        self.assertEqual(user.role, User.Role.MONITORING_TEAM)
        self.assertFalse(user.has_perm("accounts.review_registration_request"))

    def test_administrator_can_activate_and_deactivate_accounts(self):
        user = User.objects.create_user(
            username="managed-user",
            email="managed@example.com",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICAL_ENGINEER,
            is_active=False,
        )
        self.client.force_login(self.admin)
        url = reverse("accounts:user_update", args=(user.pk,))
        user_data = {
            "username": user.username,
            "email": user.email,
            "first_name": "Managed",
            "last_name": "Employee",
            "mobile_number": "01711-000111",
            "address": "Dhaka",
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
        self.assertContains(response, self.admin.employee_id)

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

        readonly_fields = model_admin.get_readonly_fields(request, self.admin)
        self.assertIn("role", readonly_fields)
        self.assertIn("is_active", readonly_fields)

    def test_system_administrator_cannot_deactivate_own_account(self):
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:user_update", args=(self.admin.pk,)),
            {
                "username": self.admin.username,
                "email": self.admin.email,
                "first_name": "",
                "last_name": "",
                "role": User.Role.SYSTEM_ADMINISTRATOR,
            },
        )

        self.assertRedirects(response, reverse("accounts:user_list"))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)


class EmployeeIdGenerationTests(TestCase):
    def test_employee_numbers_are_global_and_consumer_sequence_is_separate(self):
        employee_roles = (
            User.Role.ASSISTANT_GENERAL_MANAGER,
            User.Role.DEPUTY_GENERAL_MANAGER,
            User.Role.GENERAL_MANAGER,
            User.Role.ELECTRICAL_ENGINEER,
            User.Role.FIELD_TECHNICIAN,
            User.Role.CUSTOMER_SUPPORT_OFFICER,
            User.Role.MONITORING_TEAM,
        )
        prefixes = ("AD", "DG", "GM", "EE", "LM", "CS", "MT")
        employees = [
            User.objects.create_user(
                username=f"employee-{index}",
                password=TEST_PASSWORD,
                role=role,
            )
            for index, role in enumerate(employee_roles)
        ]
        consumers = [
            User.objects.create_user(
                username=f"consumer-{index}",
                password=TEST_PASSWORD,
                role=User.Role.ELECTRICITY_CONSUMER,
            )
            for index in range(2)
        ]

        self.assertEqual([user.employee_number for user in employees], list(range(1, 8)))
        self.assertEqual([user.employee_number for user in consumers], [1, 2])
        for user, prefix in zip(employees, prefixes):
            self.assertRegex(user.employee_id, rf"^{prefix}\d{{5}}$")
        self.assertEqual(
            len({user.employee_id for user in (*employees, *consumers)}),
            len(employees) + len(consumers),
        )
        self.assertEqual(
            EmployeeIdSequence.objects.get(role="employee").last_value,
            7,
        )
        self.assertEqual(
            EmployeeIdSequence.objects.get(role="consumer").last_value,
            2,
        )

    def test_unrelated_edits_keep_id_and_designation_changes_require_promotion(self):
        employee = User.objects.create_user(
            username="immutable-employee",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        original_employee_id = employee.employee_id
        employee.first_name = "Updated"
        employee.save()
        self.assertEqual(employee.employee_id, original_employee_id)

        employee.role = User.Role.DEPUTY_GENERAL_MANAGER
        with self.assertRaises(ValidationError):
            employee.save()

        employee.refresh_from_db()
        self.assertEqual(employee.role, User.Role.ASSISTANT_GENERAL_MANAGER)
        self.assertEqual(employee.employee_id, original_employee_id)

    def test_database_unique_constraint_prevents_duplicate_ids(self):
        first = User.objects.create_user(
            username="first-unique-user",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        second = User.objects.create_user(
            username="second-unique-user",
            password=TEST_PASSWORD,
            role=User.Role.DEPUTY_GENERAL_MANAGER,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=second.pk).update(employee_id=first.employee_id)

    def test_deleted_users_do_not_cause_employee_id_reuse(self):
        first_manager = User.objects.create_user(
            username="deleted-manager",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        self.assertEqual(first_manager.employee_id, "AD00001")
        first_manager.employee_profile.delete()
        first_manager.delete()

        next_manager = User.objects.create_user(
            username="replacement-manager",
            password=TEST_PASSWORD,
            role=User.Role.DEPUTY_GENERAL_MANAGER,
        )
        self.assertEqual(next_manager.employee_id, "DG00002")


class EmployeeIdConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        for role in ("administrator", "employee", "consumer"):
            EmployeeIdSequence.objects.get_or_create(
                role=role,
                defaults={"last_value": 0},
            )

    def test_concurrent_user_creation_allocates_distinct_ids(self):
        worker_count = 5
        start = Barrier(worker_count)

        def create_user(index):
            close_old_connections()
            start.wait(timeout=10)
            user = User.objects.create_user(
                username=f"concurrent-manager-{index}",
                password=TEST_PASSWORD,
                role=User.Role.ASSISTANT_GENERAL_MANAGER,
            )
            employee_id = user.employee_id
            close_old_connections()
            return employee_id

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            employee_ids = list(executor.map(create_user, range(worker_count)))

        self.assertEqual(len(set(employee_ids)), worker_count)
        self.assertSetEqual(
            set(employee_ids),
            {f"AD{sequence:05d}" for sequence in range(1, worker_count + 1)},
        )


class EmployeeIdMigrationTests(TransactionTestCase):
    reset_sequences = True

    def test_existing_users_receive_ids_without_changing_primary_key_or_password(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("accounts", "0002_registrationrequest")])
        old_apps = executor.loader.project_state(
            [("accounts", "0002_registrationrequest")]
        ).apps
        HistoricalUser = old_apps.get_model("accounts", "User")
        existing_user = HistoricalUser.objects.create(
            username="legacy-manager",
            password="existing-password-hash",
            role="agm_dgm",
        )
        existing_engineer = HistoricalUser.objects.create(
            username="legacy-engineer",
            password="another-existing-password-hash",
            role="electrical_engineer",
        )
        HistoricalRegistrationRequest = old_apps.get_model(
            "accounts",
            "RegistrationRequest",
        )
        legacy_request = HistoricalRegistrationRequest.objects.create(
            full_name="Legacy Manager Request",
            username="legacy-manager-request",
            email="legacy-manager-request@example.com",
            phone_number="01711111111",
            requested_role="agm_dgm",
        )
        existing_pk = existing_user.pk
        existing_password = existing_user.password
        engineer_pk = existing_engineer.pk
        core_apps = executor.loader.project_state(
            [("core", "0009_engineer_area_office_postings")]
        ).apps
        Organization = core_apps.get_model("core", "PBSOrganization")
        Headquarters = core_apps.get_model("core", "Headquarters")
        AreaOffice = core_apps.get_model("core", "AreaOffice")
        AreaOfficeAssignment = core_apps.get_model(
            "core",
            "AGMAreaOfficeAssignment",
        )
        organization = Organization.objects.create(
            name="Legacy Review PBS",
            code="LRPBS",
            sequence=1,
        )
        headquarters = Headquarters.objects.create(
            organization_id=organization.pk,
            name="Legacy Review Headquarters",
            code="LRPBS-HQ",
        )
        area_office = AreaOffice.objects.create(
            headquarters_id=headquarters.pk,
            name="Legacy Review Area Office",
            code="LRPBS-AO001",
            sequence=1,
        )
        assignment = AreaOfficeAssignment.objects.create(
            user_id=existing_pk,
            area_office_id=area_office.pk,
            is_active=True,
        )

        try:
            executor = MigrationExecutor(connection)
            target_migration = "0004_user_address_user_employee_number_user_mobile_number_and_more"
            executor.migrate([("accounts", target_migration)])
            migrated_apps = executor.loader.project_state(
                [("accounts", target_migration)]
            ).apps
            MigratedUser = migrated_apps.get_model("accounts", "User")
            migrated_user = MigratedUser.objects.get(pk=existing_pk)

            self.assertEqual(migrated_user.username, "legacy-manager")
            self.assertEqual(migrated_user.password, existing_password)
            self.assertEqual(migrated_user.employee_id, "AD00001")
            self.assertEqual(migrated_user.employee_number, 1)
            self.assertEqual(migrated_user.role, "agm_dgm")
            migrated_engineer = MigratedUser.objects.get(pk=engineer_pk)
            self.assertEqual(migrated_engineer.role, "electrical_engineer")
            self.assertEqual(migrated_engineer.employee_id, "EE00002")
            self.assertEqual(migrated_engineer.employee_number, 2)
            LegacyIdentifier = migrated_apps.get_model(
                "accounts",
                "LegacyEmployeeIdentifier",
            )
            self.assertEqual(
                LegacyIdentifier.objects.get(user_id=existing_pk).previous_employee_id,
                "AD001",
            )

            review_migration = "0007_remove_agm_dgm_role"
            executor = MigrationExecutor(connection)
            executor.migrate([("accounts", review_migration)])
            review_apps = executor.loader.project_state(
                [("accounts", review_migration)]
            ).apps
            ReviewUser = review_apps.get_model("accounts", "User")
            reviewed_user = ReviewUser.objects.get(pk=existing_pk)
            self.assertEqual(
                reviewed_user.role,
                "designation_review_required",
            )
            self.assertFalse(reviewed_user.is_active)
            ReviewRequest = review_apps.get_model(
                "accounts",
                "RegistrationRequest",
            )
            self.assertEqual(
                ReviewRequest.objects.get(pk=legacy_request.pk).requested_role,
                "designation_review_required",
            )
            ReviewAssignment = review_apps.get_model(
                "core",
                "AGMAreaOfficeAssignment",
            )
            paused_assignment = ReviewAssignment.objects.get(pk=assignment.pk)
            self.assertFalse(paused_assignment.is_active)
            self.assertIsNone(paused_assignment.end_date)
            self.assertEqual(
                paused_assignment.transfer_reason,
                "Paused pending administrator designation review.",
            )
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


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
        cls.org = PBSOrganization.objects.create(name="Test Consumer PBS")
        cls.hq = Headquarters.objects.create(organization=cls.org, name="Test HQ")
        cls.office = AreaOffice.objects.create(headquarters=cls.hq, name="Test Area")
        cls.substation = Substation.objects.create(area_office=cls.office, name="Test SS")
        cls.feeder = Feeder.objects.create(substation=cls.substation, name="Test Feeder")

    def registration_data(self, **overrides):
        data = {
            "full_name": "Applicant Example",
            "username": "applicant",
            "email": "applicant@example.com",
            "phone_number": "+1 (604) 555-0182",
            "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
            "requested_load_kw": "2.50",
            "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
            "headquarters": self.hq.pk,
            "area_office": self.office.pk,
            "requested_role": User.Role.ELECTRICITY_CONSUMER,
            "password": TEST_PASSWORD,
            "confirm_password": TEST_PASSWORD,
            "address": "123 Utility Road",
            "application_remarks": "Household lighting and water pump.",
        }
        return {**data, **overrides}

    def create_request(self, **overrides):
        form = RegistrationRequestForm(data=self.registration_data(**overrides))
        self.assertTrue(form.is_valid(), form.errors)
        return form.save()

    def test_registration_page_is_public_and_submission_stays_pending(self):
        page = self.client.get(reverse("accounts:register"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Request a consumer account")

        response = self.client.post(
            reverse("accounts:register"),
            self.registration_data(),
            follow=True,
        )

        self.assertContains(
            response,
            "Your consumer registration request has been submitted successfully. "
            "Your application is awaiting administrator approval.",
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
            self.registration_data(
                email="another@example.com",
                phone_number="+1 (604) 555-0199",
            ),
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
                phone_number="+1 (604) 555-0198",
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
                "role": User.Role.ELECTRICITY_CONSUMER,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "pending administrator approval")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_administrator_approval_creates_user_and_enables_role_login(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:approve_registration_request", args=(registration.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
                "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
                "sanctioned_load_kw": "2.50",
                "feeder": self.feeder.pk,
            },
        )

        self.assertRedirects(response, reverse("accounts:registration_request_list"))
        registration.refresh_from_db()
        self.assertEqual(registration.status, RegistrationRequest.Status.APPROVED)
        self.assertEqual(registration.password_digest, "")
        user = User.objects.get(username="applicant")
        self.assertEqual(user.role, User.Role.ELECTRICITY_CONSUMER)
        self.assertTrue(user.employee_id.startswith("EC"))
        self.assertTrue(user.is_active)
        self.assertTrue(user.check_password(TEST_PASSWORD))
        self.assertTrue(user.consumer_profile.is_approved)
        self.assertRegex(
            user.consumer_profile.consumer_number,
            rf"^{self.office.code}-F01-0000001$",
        )

        self.client.logout()
        login_response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "applicant",
                "password": TEST_PASSWORD,
                "role": User.Role.ELECTRICITY_CONSUMER,
            },
        )
        self.assertRedirects(
            login_response,
            reverse(ROLE_DASHBOARD_URLS[User.Role.ELECTRICITY_CONSUMER]),
            fetch_redirect_response=False,
        )

    def test_administrator_rejection_retains_request_without_creating_user(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse("accounts:reject_registration_request", args=(registration.pk,)),
            {"rejection_reason": "Address could not be verified."},
        )

        self.assertRedirects(response, reverse("accounts:registration_request_list"))
        registration.refresh_from_db()
        self.assertEqual(registration.status, RegistrationRequest.Status.REJECTED)
        self.assertEqual(registration.rejection_reason, "Address could not be verified.")
        self.assertEqual(registration.password_digest, "")
        self.assertFalse(User.objects.filter(username="applicant").exists())

        self.client.logout()
        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "applicant",
                "password": TEST_PASSWORD,
                "role": User.Role.ELECTRICITY_CONSUMER,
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
            phone_number="+1 (604) 555-0183",
        )
        rejected = self.create_request(
            username="rejected-applicant",
            email="rejected@example.com",
            phone_number="+1 (604) 555-0184",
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
        self.assertContains(response, "Consumer Requests")
        self.assertEqual(pending.status, RegistrationRequest.Status.PENDING)

    def test_administrator_can_view_request_without_exposing_password_hash(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("accounts:registration_request_detail", args=(registration.pk,))
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Applicant Example")
        self.assertContains(response, "Household lighting and water pump.")
        self.assertNotContains(response, registration.password_digest)

    def test_request_queue_renders_filters_and_pending_actions(self):
        registration = self.create_request()
        self.client.force_login(self.admin)

        response = self.client.get(reverse("accounts:registration_request_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="registrationRequestSearch"')
        self.assertContains(response, 'id="registrationRoleFilter"')
        self.assertContains(response, 'id="registrationStatusFilter"')
        self.assertContains(response, "Review &amp; assign feeder")
        self.assertContains(response, registration.full_name)


class EmployeeAccountCreationPolicyTests(TestCase):
    """Employee accounts are created only by System Administrators; public
    registration is limited to Electricity Consumers."""

    EMPLOYEE_ROLE_PREFIXES = {
        User.Role.ASSISTANT_GENERAL_MANAGER: "AD",
        User.Role.DEPUTY_GENERAL_MANAGER: "DG",
        User.Role.GENERAL_MANAGER: "GM",
        User.Role.ELECTRICAL_ENGINEER: "EE",
        User.Role.FIELD_TECHNICIAN: "LM",
        User.Role.CUSTOMER_SUPPORT_OFFICER: "CS",
        User.Role.MONITORING_TEAM: "MT",
    }

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="policy-admin",
            email="policy-admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        permission = Permission.objects.get(codename="review_registration_request")
        cls.admin.user_permissions.add(permission)
        cls.org = PBSOrganization.objects.create(name="Policy Consumer PBS")
        cls.hq = Headquarters.objects.create(organization=cls.org, name="Policy HQ")
        cls.office = AreaOffice.objects.create(headquarters=cls.hq, name="Policy Area")
        cls.substation = Substation.objects.create(area_office=cls.office, name="Policy SS")
        cls.feeder = Feeder.objects.create(substation=cls.substation, name="Policy Feeder")

    def registration_data(self, **overrides):
        data = {
            "full_name": "Consumer Example",
            "username": "consumer-applicant",
            "email": "consumer@example.com",
            "phone_number": "01711-000000",
            "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
            "requested_load_kw": "2.00",
            "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
            "headquarters": self.hq.pk,
            "area_office": self.office.pk,
            "password": TEST_PASSWORD,
            "confirm_password": TEST_PASSWORD,
            "address": "Village Road",
            "application_remarks": "Household connection",
        }
        return {**data, **overrides}

    def employee_data(self, **overrides):
        data = {
            "username": "new-employee",
            "first_name": "Karim",
            "last_name": "Uddin",
            "email": "new-employee@example.com",
            "mobile_number": "+8801712345678",
            "address": "Faridpur Sadar",
            "password": TEST_PASSWORD,
            "role": User.Role.FIELD_TECHNICIAN,
        }
        return {**data, **overrides}

    # Public pages -------------------------------------------------------

    def test_public_pages_offer_only_consumer_registration(self):
        login_page = self.client.get(reverse("accounts:login"))
        self.assertContains(login_page, "Consumer registration")
        self.assertNotContains(login_page, ">Register<")

        register_page = self.client.get(reverse("accounts:register"))
        self.assertContains(register_page, "Electricity Consumer / Customer")
        self.assertNotContains(register_page, 'value="agm_dgm"')
        self.assertNotContains(register_page, 'value="electrical_engineer"')
        self.assertNotContains(register_page, 'value="monitoring_team"')

        landing_page = self.client.get("/")
        self.assertNotContains(landing_page, "Register")

    def test_create_employee_username_is_blank_by_default(self):
        form = UserCreateForm()
        self.assertEqual(form["username"].value(), "")

    # Consumer registration --------------------------------------------

    def test_consumer_registration_creates_pending_consumer_request(self):
        response = self.client.post(
            reverse("accounts:register"),
            self.registration_data(),
            follow=True,
        )
        self.assertContains(response, "submitted successfully")
        registration = RegistrationRequest.objects.get(username="consumer-applicant")
        self.assertEqual(registration.requested_role, User.Role.ELECTRICITY_CONSUMER)
        self.assertEqual(registration.status, RegistrationRequest.Status.PENDING)
        self.assertFalse(User.objects.filter(username="consumer-applicant").exists())

    def test_consumer_request_approval_creates_active_consumer_with_ec_id(self):
        self.client.post(reverse("accounts:register"), self.registration_data())
        registration = RegistrationRequest.objects.get(username="consumer-applicant")
        self.client.force_login(self.admin)

        self.client.post(
            reverse("accounts:approve_registration_request", args=(registration.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
                "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
                "sanctioned_load_kw": "2.00",
                "feeder": self.feeder.pk,
            },
        )

        consumer = User.objects.get(username="consumer-applicant")
        self.assertEqual(consumer.role, User.Role.ELECTRICITY_CONSUMER)
        self.assertRegex(consumer.employee_id, r"^EC\d{5}$")
        self.assertTrue(consumer.is_active)

    # Employee registration denial -------------------------------------

    def test_public_registration_rejects_every_employee_and_admin_role(self):
        denied_roles = (*self.EMPLOYEE_ROLE_PREFIXES, User.Role.SYSTEM_ADMINISTRATOR)
        for index, role in enumerate(denied_roles):
            with self.subTest(role=role):
                response = self.client.post(
                    reverse("accounts:register"),
                    self.registration_data(
                        username=f"employee-applicant-{index}",
                        email=f"employee-applicant-{index}@example.com",
                        requested_role=role,
                    ),
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    "Public registration is available only for Electricity Consumers.",
                )
        self.assertEqual(RegistrationRequest.objects.count(), 0)
        self.assertFalse(
            User.objects.filter(username__startswith="employee-applicant").exists()
        )

    def test_legacy_pending_employee_request_cannot_be_approved(self):
        legacy = RegistrationRequest.objects.create(
            full_name="Legacy Engineer",
            username="legacy-engineer",
            email="legacy-engineer@example.com",
            phone_number="01711-111111",
            requested_role=User.Role.ELECTRICAL_ENGINEER,
            password_digest="pbkdf2_sha256$placeholder",
        )
        self.client.force_login(self.admin)

        list_page = self.client.get(reverse("accounts:registration_request_list"))
        self.assertContains(list_page, "Employee request disabled")
        self.assertNotContains(
            list_page,
            reverse("accounts:approve_registration_request", args=(legacy.pk,)),
        )

        response = self.client.post(
            reverse("accounts:approve_registration_request", args=(legacy.pk,)),
            follow=True,
        )
        self.assertContains(response, "Employee registration requests can no longer be approved")
        legacy.refresh_from_db()
        self.assertEqual(legacy.status, RegistrationRequest.Status.PENDING)
        self.assertFalse(User.objects.filter(username="legacy-engineer").exists())

        reject_response = self.client.post(
            reverse("accounts:reject_registration_request", args=(legacy.pk,)),
            {"rejection_reason": "Employee registration is disabled."},
        )
        self.assertRedirects(reject_response, reverse("accounts:registration_request_list"))
        legacy.refresh_from_db()
        self.assertEqual(legacy.status, RegistrationRequest.Status.REJECTED)

    # Administrator-only employee creation -----------------------------

    def test_administrator_creates_each_employee_role_with_generated_id(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("accounts:user_list"))
        self.assertContains(page, "Create employee")

        for index, (role, prefix) in enumerate(self.EMPLOYEE_ROLE_PREFIXES.items()):
            with self.subTest(role=role):
                response = self.client.post(
                    reverse("accounts:user_create"),
                    self.employee_data(
                        username=f"employee-{index}",
                        email=f"employee-{index}@example.com",
                        role=role,
                    ),
                    follow=True,
                )
                employee = User.objects.get(username=f"employee-{index}")
                self.assertEqual(employee.role, role)
                self.assertRegex(employee.employee_id, rf"^{prefix}\d{{5}}$")
                self.assertTrue(employee.is_active)
                self.assertTrue(employee.check_password(TEST_PASSWORD))
                self.assertNotEqual(employee.password, TEST_PASSWORD)
                self.assertEqual(employee.mobile_number, "+8801712345678")
                self.assertEqual(employee.address, "Faridpur Sadar")
                self.assertContains(response, employee.employee_id)

    def test_employee_contact_information_is_validated_and_displayed(self):
        self.client.force_login(self.admin)
        invalid_response = self.client.post(
            reverse("accounts:user_create"),
            self.employee_data(mobile_number="123"),
        )
        self.assertContains(
            invalid_response,
            "Enter a mobile number containing 7 to 15 digits.",
        )
        self.assertFalse(User.objects.filter(username="new-employee").exists())

        self.client.post(reverse("accounts:user_create"), self.employee_data())
        employee = User.objects.get(username="new-employee")
        self.assertEqual(employee.mobile_number, "+8801712345678")
        self.assertEqual(employee.address, "Faridpur Sadar")

        management_page = self.client.get(reverse("accounts:user_list"))
        self.assertContains(management_page, employee.mobile_number)
        self.assertContains(management_page, employee.address)

        self.client.force_login(employee)
        profile_page = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile_page, employee.mobile_number)
        self.assertContains(profile_page, employee.address)

    def test_created_employee_is_active_and_can_log_in(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("accounts:user_create"),
            self.employee_data(role=User.Role.MONITORING_TEAM),
        )
        self.client.logout()

        response = self.client.post(
            reverse("accounts:login"),
            {
                "username": "new-employee",
                "password": TEST_PASSWORD,
                "role": User.Role.MONITORING_TEAM,
            },
        )
        self.assertRedirects(
            response,
            reverse(ROLE_DASHBOARD_URLS[User.Role.MONITORING_TEAM]),
            fetch_redirect_response=False,
        )

    def test_create_employee_ignores_submitted_inactive_flag(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("accounts:user_create"), self.employee_data())
        self.assertTrue(User.objects.get(username="new-employee").is_active)

    def test_create_employee_rejects_non_employee_roles(self):
        self.client.force_login(self.admin)
        for role in (User.Role.SYSTEM_ADMINISTRATOR, User.Role.ELECTRICITY_CONSUMER):
            with self.subTest(role=role):
                response = self.client.post(
                    reverse("accounts:user_create"),
                    self.employee_data(username=f"bad-{role}", role=role),
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(User.objects.filter(username=f"bad-{role}").exists())

    def test_create_employee_rejects_duplicate_username_and_email(self):
        User.objects.create_user(
            username="existing-employee",
            email="existing-employee@example.com",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("accounts:user_create"),
            self.employee_data(
                username="EXISTING-employee",
                email="Existing-Employee@example.com",
            ),
        )
        self.assertContains(response, "An account already uses this username.")
        self.assertContains(response, "An account already uses this email address.")
        self.assertEqual(User.objects.filter(role=User.Role.FIELD_TECHNICIAN).count(), 0)

    def test_employee_id_sequence_is_not_consumed_by_rejected_submissions(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("accounts:user_create"),
            self.employee_data(password="short"),
        )
        self.client.post(reverse("accounts:user_create"), self.employee_data())
        self.assertEqual(User.objects.get(username="new-employee").employee_id, "LM00001")

    # Unauthorized access ----------------------------------------------

    def test_non_administrators_cannot_create_employees(self):
        url = reverse("accounts:user_create")
        anonymous = self.client.post(url, self.employee_data())
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn(reverse("accounts:login"), anonymous.url)

        for index, role in enumerate(
            (*self.EMPLOYEE_ROLE_PREFIXES, User.Role.ELECTRICITY_CONSUMER)
        ):
            with self.subTest(role=role):
                actor = User.objects.create_user(
                    username=f"actor-{index}",
                    password=TEST_PASSWORD,
                    role=role,
                )
                self.client.force_login(actor)
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        url,
                        self.employee_data(
                            username=f"sneaky-{index}",
                            email=f"sneaky-{index}@example.com",
                        ),
                    ).status_code,
                    403,
                )
        self.assertFalse(User.objects.filter(username__startswith="sneaky").exists())
        self.assertFalse(User.objects.filter(username="new-employee").exists())


class PromotionWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="promotion-admin",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )

    def create_employee(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("accounts:user_create"),
            {
                "username": "promotion-employee",
                "first_name": "Rahim",
                "last_name": "Ahmed",
                "email": "rahim@example.com",
                "mobile_number": "+8801712345678",
                "address": "Faridpur",
                "password": TEST_PASSWORD,
                "role": User.Role.ASSISTANT_GENERAL_MANAGER,
            },
        )
        self.assertRedirects(response, reverse("accounts:user_list"))
        return User.objects.get(username="promotion-employee")

    def promote(self, employee, designation, effective_date, remarks=""):
        return self.client.post(
            reverse("accounts:employee_promote", args=(employee.pk,)),
            {
                "designation": designation,
                "effective_date": effective_date.isoformat(),
                "remarks": remarks,
            },
        )

    def test_promotions_keep_employee_number_and_record_full_chronology(self):
        employee = self.create_employee()
        employee_number = employee.employee_number
        initial = employee.promotion_history.get()
        first_date = timezone.localdate() + timedelta(days=1)
        second_date = first_date + timedelta(days=1)

        first_response = self.promote(
            employee,
            User.Role.DEPUTY_GENERAL_MANAGER,
            first_date,
            "First promotion",
        )
        employee.refresh_from_db()
        first = employee.promotion_history.get(
            new_designation=User.Role.DEPUTY_GENERAL_MANAGER
        )
        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(employee.role, User.Role.DEPUTY_GENERAL_MANAGER)
        self.assertEqual(employee.employee_number, employee_number)
        self.assertEqual(employee.employee_id, f"DG{employee_number:05d}")
        self.assertEqual(first.previous_designation, "AGM")
        self.assertEqual(first.new_designation, User.Role.DEPUTY_GENERAL_MANAGER)
        self.assertEqual(first.previous_employee_id, initial.new_employee_id)
        self.assertEqual(first.new_employee_id, employee.employee_id)
        self.assertEqual(first.effective_date, first_date)
        self.assertIsNotNone(first.recorded_at)
        self.assertEqual(first.recorded_by, self.admin)
        self.assertEqual(first.remarks, "First promotion")

        second_response = self.promote(
            employee,
            User.Role.GENERAL_MANAGER,
            second_date,
            "Second promotion",
        )
        employee.refresh_from_db()
        self.assertEqual(second_response.status_code, 302)
        self.assertEqual(employee.role, User.Role.GENERAL_MANAGER)
        self.assertEqual(employee.employee_number, employee_number)
        self.assertEqual(employee.employee_id, f"GM{employee_number:05d}")
        records = list(employee.promotion_history.all())
        self.assertEqual(
            [record.new_designation for record in records],
            [
                User.Role.ASSISTANT_GENERAL_MANAGER,
                User.Role.DEPUTY_GENERAL_MANAGER,
                User.Role.GENERAL_MANAGER,
            ],
        )
        self.assertEqual(records[-1].previous_employee_id, first.new_employee_id)
        self.assertEqual(records[-1].effective_date, second_date)
        self.assertEqual(records[-1].recorded_by, self.admin)

        history_page = self.client.get(
            reverse("accounts:promotion_history"),
            {
                "employee": employee.employee_id,
                "designation": User.Role.GENERAL_MANAGER,
                "date_from": second_date.isoformat(),
                "date_to": second_date.isoformat(),
            },
        )
        self.assertEqual(history_page.status_code, 200)
        self.assertEqual(len(history_page.context["records"]), 1)
        self.assertContains(history_page, "Second promotion")

        self.client.force_login(employee)
        profile_page = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile_page, "Promotion history")
        self.assertContains(profile_page, "AGM")
        self.assertContains(profile_page, "DGM")
        self.assertContains(profile_page, "GM")
        self.assertContains(profile_page, f"GM{employee_number:05d}")

    def test_only_system_administrator_can_record_promotions(self):
        employee = self.create_employee()
        actor = User.objects.create_user(
            username="promotion-consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        self.client.force_login(actor)
        response = self.promote(
            employee,
            User.Role.DEPUTY_GENERAL_MANAGER,
            timezone.localdate(),
        )
        self.assertEqual(response.status_code, 403)
        employee.refresh_from_db()
        self.assertEqual(employee.role, User.Role.ASSISTANT_GENERAL_MANAGER)
        self.assertEqual(employee.promotion_history.count(), 1)


class ConsumerNumberingAndProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="consumer-admin",
            email="consumer-admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        permission = Permission.objects.get(codename="review_registration_request")
        cls.admin.user_permissions.add(permission)

        cls.bpbs = PBSOrganization.objects.create(name="Bagerhat Consumer PBS")
        cls.bpbs_hq = Headquarters.objects.create(organization=cls.bpbs, name="Bagerhat Consumer HQ")
        cls.mongla = AreaOffice.objects.create(headquarters=cls.bpbs_hq, name="Mongla Consumer")
        cls.mongla_ss = Substation.objects.create(area_office=cls.mongla, name="Mongla Consumer SS")
        cls.mongla_f1 = Feeder.objects.create(substation=cls.mongla_ss, name="Mongla F1")
        cls.mongla_f2 = Feeder.objects.create(substation=cls.mongla_ss, name="Mongla F2")

        cls.fpbs = PBSOrganization.objects.create(name="Faridpur Consumer PBS")
        cls.fpbs_hq = Headquarters.objects.create(organization=cls.fpbs, name="Faridpur Consumer HQ")
        cls.sadar = AreaOffice.objects.create(headquarters=cls.fpbs_hq, name="Faridpur Sadar Consumer")
        cls.sadar_ss = Substation.objects.create(area_office=cls.sadar, name="Sadar Consumer SS")
        cls.sadar_f1 = Feeder.objects.create(substation=cls.sadar_ss, name="Sadar F1")

    def _register(self, idx, hq, office, **overrides):
        payload = {
            "full_name": f"Consumer {idx}",
            "username": f"cons-{idx}",
            "email": f"cons-{idx}@example.com",
            "phone_number": f"01711000{idx:03d}",
            "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
            "requested_load_kw": "3.00",
            "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
            "headquarters": hq.pk,
            "area_office": office.pk,
            "password": TEST_PASSWORD,
            "confirm_password": TEST_PASSWORD,
            "address": f"House {idx}, Utility Road",
            "village_locality": "Sample Village",
            "post_office": "Sample PO",
            "postal_code": "9350",
            "application_remarks": "Standard residential supply.",
        }
        payload.update(overrides)
        return self.client.post(reverse("accounts:register"), payload)

    def test_employee_and_consumer_profiles_are_mutually_exclusive(self):
        emp = User.objects.create_user(
            username="sep-emp",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICAL_ENGINEER,
        )
        self.assertTrue(EmployeeProfile.objects.filter(user=emp).exists())
        with self.assertRaises(ValidationError):
            ConsumerProfile.objects.create(user=emp)

        cons = User.objects.create_user(
            username="sep-cons",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        cons_profile = ConsumerProfile.objects.create(user=cons)
        with self.assertRaises(ValidationError):
            EmployeeProfile.objects.create(
                user=cons,
                employee_number=99999,
                employee_id="EC99999",
                designation=User.Role.ELECTRICAL_ENGINEER,
            )

        self.client.force_login(self.admin)
        emp_page = self.client.get(reverse("accounts:user_list"))
        self.assertContains(emp_page, "sep-emp")
        self.assertNotContains(emp_page, "sep-cons")

        cons_page = self.client.get(reverse("accounts:consumer_list"))
        self.assertContains(cons_page, "sep-cons")
        self.assertNotContains(cons_page, "sep-emp")
        self.assertTrue(cons_profile.pk)

    def test_cascading_area_office_endpoint_and_server_side_validation(self):
        resp = self.client.get(
            reverse("accounts:register_area_office_options"),
            {"headquarters_id": self.bpbs_hq.pk},
        )
        self.assertEqual(resp.status_code, 200)
        options = resp.json()["options"]
        self.assertEqual([o["id"] for o in options], [self.mongla.pk])
        self.assertIn(self.mongla.code, options[0]["text"])

        # Mismatched HQ + Area Office must be rejected server-side.
        bad = self._register(99, self.bpbs_hq, self.sadar)
        self.assertEqual(bad.status_code, 200)
        self.assertContains(
            bad,
            "Select a valid choice.",
        )
        self.assertFalse(RegistrationRequest.objects.filter(username="cons-99").exists())

    def test_global_7_digit_consumer_numbering_and_feeder_validation(self):
        self._register(1, self.bpbs_hq, self.mongla)
        self._register(2, self.bpbs_hq, self.mongla)
        self._register(3, self.fpbs_hq, self.sadar)
        req1 = RegistrationRequest.objects.get(username="cons-1")
        req2 = RegistrationRequest.objects.get(username="cons-2")
        req3 = RegistrationRequest.objects.get(username="cons-3")

        self.client.force_login(self.admin)

        # Reject assigning feeder from another Area Office.
        wrong_feeder = self.client.post(
            reverse("accounts:approve_registration_request", args=(req1.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
                "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
                "sanctioned_load_kw": "3.00",
                "feeder": self.sadar_f1.pk,
            },
        )
        self.assertEqual(wrong_feeder.status_code, 400)
        req1.refresh_from_db()
        self.assertEqual(req1.status, RegistrationRequest.Status.PENDING)

        # Approve sequentially across different offices and feeders.
        self.client.post(
            reverse("accounts:approve_registration_request", args=(req1.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.RESIDENTIAL,
                "connection_type": RegistrationRequest.ConnectionType.SINGLE_PHASE,
                "sanctioned_load_kw": "3.00",
                "feeder": self.mongla_f1.pk,
            },
        )
        self.client.post(
            reverse("accounts:approve_registration_request", args=(req2.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.COMMERCIAL,
                "connection_type": RegistrationRequest.ConnectionType.THREE_PHASE,
                "sanctioned_load_kw": "5.00",
                "feeder": self.mongla_f2.pk,
            },
        )
        self.client.post(
            reverse("accounts:approve_registration_request", args=(req3.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.AGRICULTURAL,
                "connection_type": RegistrationRequest.ConnectionType.THREE_PHASE,
                "sanctioned_load_kw": "7.50",
                "feeder": self.sadar_f1.pk,
            },
        )

        cp1 = ConsumerProfile.objects.get(user__username="cons-1")
        cp2 = ConsumerProfile.objects.get(user__username="cons-2")
        cp3 = ConsumerProfile.objects.get(user__username="cons-3")
        self.assertEqual(cp1.consumer_number, f"{self.mongla.code}-F01-0000001")
        self.assertEqual(cp2.consumer_number, f"{self.mongla.code}-F02-0000002")
        self.assertEqual(cp3.consumer_number, f"{self.sadar.code}-F01-0000003")

        # Repeated approval must not allocate another number.
        self.client.post(
            reverse("accounts:approve_registration_request", args=(req1.pk,)),
            {"feeder": self.mongla_f2.pk},
        )
        self.assertEqual(
            ConsumerNumberSequence.objects.get(key="global").last_value,
            3,
        )

        # Reassigning feeder preserves permanent consumer_number and records history.
        assign_consumer_feeder(
            cp1,
            self.sadar,
            self.sadar_f1,
            actor=self.admin,
            remarks="Area transfer",
        )
        cp1.refresh_from_db()
        self.assertEqual(cp1.consumer_number, f"{self.mongla.code}-F01-0000001")
        self.assertEqual(cp1.feeder_id, self.sadar_f1.pk)
        self.assertEqual(cp1.area_office_id, self.sadar.pk)
        self.assertEqual(cp1.assignment_history.count(), 2)
        self.assertEqual(cp1.assignment_history.filter(is_active=True).count(), 1)

    def test_unapproved_consumer_cannot_access_approved_services_and_device_mapping_works(self):
        pending_user = User.objects.create_user(
            username="mig-consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        cp = ConsumerProfile.objects.create(
            user=pending_user,
            mobile_number="01799000111",
            application_status=ConsumerProfile.ApplicationStatus.MIGRATION_REVIEW,
        )
        self.client.force_login(pending_user)
        self.assertEqual(self.client.get(reverse("dashboard:complaints")).status_code, 403)
        self.assertEqual(self.client.get(reverse("dashboard:billing")).status_code, 403)
        self.assertIsNone(resolve_consumer_by_device("ESP32-NODE-01"))

        cp = assign_consumer_feeder(cp, self.mongla, self.mongla_f1, actor=self.admin)
        cp.device_identifier = "ESP32-NODE-01"
        cp.save()

        self.assertEqual(self.client.get(reverse("dashboard:complaints")).status_code, 200)
        resolved = resolve_consumer_by_device("ESP32-NODE-01")
        self.assertEqual(resolved.pk, cp.pk)
        self.assertEqual(resolved.consumer_number, f"{self.mongla.code}-F01-0000001")
        self.assertEqual(resolved.feeder_id, self.mongla_f1.pk)

    def test_cascading_hq_area_office_and_feeder_filtering_and_validation(self):
        inactive_feeder = Feeder.objects.create(
            substation=self.mongla_ss,
            name="Mongla Inactive Feeder",
            is_active=False,
        )
        # 1. BPBS HQ returns only Bagerhat Area Offices; FPBS HQ returns only Faridpur Area Offices.
        bpbs_resp = self.client.get(
            reverse("accounts:register_area_office_options"),
            {"headquarters_id": self.bpbs_hq.pk},
        )
        fpbs_resp = self.client.get(
            reverse("accounts:register_area_office_options"),
            {"headquarters_id": self.fpbs_hq.pk},
        )
        self.assertEqual([o["id"] for o in bpbs_resp.json()["options"]], [self.mongla.pk])
        self.assertEqual([o["id"] for o in fpbs_resp.json()["options"]], [self.sadar.pk])

        # 2. Feeder endpoint returns only active feeders for the selected Area Office.
        self.client.force_login(self.admin)
        mongla_feeders = self.client.get(
            reverse("accounts:consumer_feeder_options"),
            {"area_office_id": self.mongla.pk},
        ).json()["options"]
        self.assertEqual(
            [o["id"] for o in mongla_feeders],
            [self.mongla_f1.pk, self.mongla_f2.pk],
        )
        self.assertNotIn(inactive_feeder.pk, [o["id"] for o in mongla_feeders])
        self.assertNotIn(self.sadar_f1.pk, [o["id"] for o in mongla_feeders])

        sadar_feeders = self.client.get(
            reverse("accounts:consumer_feeder_options"),
            {"area_office_id": self.sadar.pk},
        ).json()["options"]
        self.assertEqual([o["id"] for o in sadar_feeders], [self.sadar_f1.pk])

        # 3. Consumer edit form starts with area_office & feeder disabled when unassigned.
        unassigned_user = User.objects.create_user(
            username="cascade-consumer",
            email="cascade@example.com",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )
        unassigned_cp = ConsumerProfile.objects.create(
            user=unassigned_user,
            mobile_number="01755000123",
            application_status=ConsumerProfile.ApplicationStatus.MIGRATION_REVIEW,
        )
        edit_url = reverse("accounts:consumer_update", args=(unassigned_cp.pk,))
        get_resp = self.client.get(edit_url)
        self.assertEqual(get_resp.status_code, 200)
        form = get_resp.context["form"]
        self.assertEqual(form.fields["area_office"].queryset.count(), 0)
        self.assertEqual(form.fields["feeder"].queryset.count(), 0)
        self.assertTrue(form.fields["area_office"].widget.attrs.get("disabled"))
        self.assertTrue(form.fields["feeder"].widget.attrs.get("disabled"))

        # 4. Cross-Headquarters submission (BPBS HQ + FPBS Area Office) is rejected server-side.
        cross_hq = self.client.post(
            edit_url,
            {
                "first_name": "Cascade",
                "last_name": "User",
                "email": "cascade@example.com",
                "mobile_number": "01755000123",
                "headquarters": self.bpbs_hq.pk,
                "area_office": self.sadar.pk,
                "feeder": self.sadar_f1.pk,
                "is_active": "on",
            },
        )
        self.assertEqual(cross_hq.status_code, 200)
        self.assertTrue(cross_hq.context["form"].errors)
        unassigned_cp.refresh_from_db()
        self.assertIsNone(unassigned_cp.area_office_id)
        self.assertIsNone(unassigned_cp.feeder_id)

        # 5. Cross-Area-Office feeder submission (BPBS Area Office + FPBS Feeder) is rejected.
        cross_feeder = self.client.post(
            edit_url,
            {
                "first_name": "Cascade",
                "last_name": "User",
                "email": "cascade@example.com",
                "mobile_number": "01755000123",
                "headquarters": self.bpbs_hq.pk,
                "area_office": self.mongla.pk,
                "feeder": self.sadar_f1.pk,
                "is_active": "on",
            },
        )
        self.assertEqual(cross_feeder.status_code, 200)
        self.assertTrue(cross_feeder.context["form"].errors)
        unassigned_cp.refresh_from_db()
        self.assertIsNone(unassigned_cp.feeder_id)

        # 6. Valid HQ + Area Office + Feeder saves cleanly and generates Consumer Number.
        valid_resp = self.client.post(
            edit_url,
            {
                "first_name": "Cascade",
                "last_name": "User",
                "email": "cascade@example.com",
                "mobile_number": "01755000123",
                "headquarters": self.bpbs_hq.pk,
                "area_office": self.mongla.pk,
                "feeder": self.mongla_f1.pk,
                "is_active": "on",
            },
        )
        self.assertRedirects(valid_resp, reverse("accounts:consumer_detail", args=(unassigned_cp.pk,)))
        unassigned_cp.refresh_from_db()
        self.assertEqual(unassigned_cp.headquarters_id, self.bpbs_hq.pk)
        self.assertEqual(unassigned_cp.area_office_id, self.mongla.pk)
        self.assertEqual(unassigned_cp.feeder_id, self.mongla_f1.pk)
        self.assertTrue(unassigned_cp.consumer_number.startswith(f"{self.mongla.code}-F01-"))

    def test_registration_form_autocomplete_attributes_do_not_affect_login(self):
        reg_resp = self.client.get(reverse("accounts:register"))
        self.assertEqual(reg_resp.status_code, 200)
        reg_html = reg_resp.content.decode()
        self.assertIn('class="registration-form" autocomplete="off"', reg_html)
        self.assertIn('name="username" autocomplete="off" maxlength="150"', reg_html)
        self.assertIn('name="password" autocomplete="new-password"', reg_html)
        self.assertIn('name="confirm_password" autocomplete="new-password"', reg_html)

        # Login form keeps its existing login autofill attributes untouched.
        login_resp = self.client.get(reverse("accounts:login"))
        self.assertEqual(login_resp.status_code, 200)
        login_html = login_resp.content.decode()
        self.assertIn('autocomplete="username"', login_html)
        self.assertIn('autocomplete="current-password"', login_html)

    def test_consumer_category_load_connection_and_sanctioned_load_workflow(self):
        from decimal import Decimal

        # 1. Invalid category, connection type, and load values are rejected on public registration.
        bad_category = self._register(
            70,
            self.bpbs_hq,
            self.mongla,
            consumer_category="invalid_cat",
        )
        self.assertEqual(bad_category.status_code, 200)
        self.assertIn("consumer_category", bad_category.context["form"].errors)

        bad_conn = self._register(
            71,
            self.bpbs_hq,
            self.mongla,
            connection_type="two_phase",
        )
        self.assertEqual(bad_conn.status_code, 200)
        self.assertIn("connection_type", bad_conn.context["form"].errors)

        for bad_load in ("0", "-1.50", "5000.01"):
            with self.subTest(bad_load=bad_load):
                resp = self._register(
                    72,
                    self.bpbs_hq,
                    self.mongla,
                    requested_load_kw=bad_load,
                )
                self.assertEqual(resp.status_code, 200)
                self.assertIn("requested_load_kw", resp.context["form"].errors)

        # 2. Valid submission stores Decimal load, category, connection type, and remarks.
        ok = self._register(
            73,
            self.bpbs_hq,
            self.mongla,
            consumer_category=RegistrationRequest.ConsumerCategory.INDUSTRIAL,
            requested_load_kw="45.50",
            connection_type=RegistrationRequest.ConnectionType.THREE_PHASE,
            application_remarks="Small rice mill with 3-phase motor.",
        )
        self.assertRedirects(ok, reverse("accounts:register"))
        req = RegistrationRequest.objects.get(username="cons-73")
        self.assertEqual(req.consumer_category, RegistrationRequest.ConsumerCategory.INDUSTRIAL)
        self.assertEqual(req.requested_load_kw, Decimal("45.50"))
        self.assertEqual(req.connection_type, RegistrationRequest.ConnectionType.THREE_PHASE)
        self.assertEqual(req.application_remarks, "Small rice mill with 3-phase motor.")

        # 3. Admin detail page displays all application details and pre-fills approval form.
        self.client.force_login(self.admin)
        detail = self.client.get(
            reverse("accounts:registration_request_detail", args=(req.pk,))
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Industrial")
        self.assertContains(detail, "45.50 kW")
        self.assertContains(detail, "Three-phase")
        self.assertContains(detail, "Small rice mill with 3-phase motor.")
        self.assertEqual(
            detail.context["approval_form"].initial["sanctioned_load_kw"],
            Decimal("45.50"),
        )

        # 4. Invalid sanctioned load blocks approval and allocates no consumer number.
        bad_approve = self.client.post(
            reverse("accounts:approve_registration_request", args=(req.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.INDUSTRIAL,
                "connection_type": RegistrationRequest.ConnectionType.THREE_PHASE,
                "sanctioned_load_kw": "0.00",
                "feeder": self.mongla_f1.pk,
            },
        )
        self.assertEqual(bad_approve.status_code, 400)
        self.assertFalse(ConsumerProfile.objects.filter(user__username="cons-73").exists())

        # 5. Admin approves with a revised sanctioned load; requested_load_kw is preserved.
        approve = self.client.post(
            reverse("accounts:approve_registration_request", args=(req.pk,)),
            {
                "consumer_category": RegistrationRequest.ConsumerCategory.COMMERCIAL,
                "connection_type": RegistrationRequest.ConnectionType.THREE_PHASE,
                "sanctioned_load_kw": "30.00",
                "feeder": self.mongla_f1.pk,
            },
        )
        self.assertRedirects(approve, reverse("accounts:registration_request_list"))
        cp = ConsumerProfile.objects.get(user__username="cons-73")
        self.assertEqual(cp.consumer_category, ConsumerProfile.ConsumerCategory.COMMERCIAL)
        self.assertEqual(cp.connection_type, ConsumerProfile.ConnectionType.THREE_PHASE)
        self.assertEqual(cp.requested_load_kw, Decimal("45.50"))
        self.assertEqual(cp.sanctioned_load_kw, Decimal("30.00"))
        self.assertEqual(cp.application_remarks, "Small rice mill with 3-phase motor.")
        self.assertRegex(cp.consumer_number, rf"^{self.mongla.code}-F01-\d{{7}}$")

        # 6. Consumer list category filter works and shows requested & sanctioned load separately.
        filtered_comm = self.client.get(
            reverse("accounts:consumer_list"),
            {"category": ConsumerProfile.ConsumerCategory.COMMERCIAL},
        )
        self.assertContains(filtered_comm, "cons-73")
        self.assertContains(filtered_comm, "45.50 kW")
        self.assertContains(filtered_comm, "30.00 kW")

        filtered_ag = self.client.get(
            reverse("accounts:consumer_list"),
            {"category": ConsumerProfile.ConsumerCategory.AGRICULTURAL},
        )
        self.assertNotContains(filtered_ag, "cons-73")

        # 7. Editing sanctioned load in Consumer Management preserves requested_load_kw.
        edit_resp = self.client.post(
            reverse("accounts:consumer_update", args=(cp.pk,)),
            {
                "first_name": "Consumer",
                "last_name": "73",
                "email": "cons-73@example.com",
                "mobile_number": "01711000073",
                "consumer_category": ConsumerProfile.ConsumerCategory.COMMERCIAL,
                "connection_type": ConsumerProfile.ConnectionType.THREE_PHASE,
                "sanctioned_load_kw": "35.25",
                "headquarters": self.bpbs_hq.pk,
                "area_office": self.mongla.pk,
                "feeder": self.mongla_f1.pk,
                "application_remarks": "Revised load after transformer upgrade.",
                "is_active": "on",
            },
        )
        self.assertRedirects(edit_resp, reverse("accounts:consumer_detail", args=(cp.pk,)))
        cp.refresh_from_db()
        self.assertEqual(cp.requested_load_kw, Decimal("45.50"))
        self.assertEqual(cp.sanctioned_load_kw, Decimal("35.25"))

        # 8. Consumer detail, profile, and dashboard show category, connection type, and both loads.
        cp_detail = self.client.get(reverse("accounts:consumer_detail", args=(cp.pk,)))
        self.assertContains(cp_detail, "Commercial")
        self.assertContains(cp_detail, "Three-phase")
        self.assertContains(cp_detail, "45.50 kW")
        self.assertContains(cp_detail, "35.25 kW")

        self.client.force_login(cp.user)
        profile_page = self.client.get(reverse("accounts:profile"))
        self.assertContains(profile_page, "Commercial")
        self.assertContains(profile_page, "45.50 kW")
        self.assertContains(profile_page, "35.25 kW")

        dashboard_page = self.client.get(
            reverse(ROLE_DASHBOARD_URLS[User.Role.ELECTRICITY_CONSUMER])
        )
        self.assertContains(dashboard_page, "Commercial")
        self.assertContains(dashboard_page, "45.50 kW")
        self.assertContains(dashboard_page, "35.25 kW")


class ConsumerApprovalConcurrencyTests(TransactionTestCase):
    def test_concurrent_feeder_assignments_allocate_distinct_global_numbers(self):
        org = PBSOrganization.objects.create(name="Concurrent Consumer PBS")
        hq = Headquarters.objects.create(organization=org, name="Concurrent HQ")
        office = AreaOffice.objects.create(headquarters=hq, name="Concurrent Area")
        ss = Substation.objects.create(area_office=office, name="Concurrent SS")
        feeder = Feeder.objects.create(substation=ss, name="Concurrent Feeder")
        admin = User.objects.create_user(
            username="conc-admin",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )

        profiles = []
        for idx in range(5):
            u = User.objects.create_user(
                username=f"conc-cons-{idx}",
                password=TEST_PASSWORD,
                role=User.Role.ELECTRICITY_CONSUMER,
            )
            profiles.append(
                ConsumerProfile.objects.create(
                    user=u,
                    headquarters=hq,
                    area_office=office,
                    mobile_number=f"01811000{idx:03d}",
                )
            )

        barrier = Barrier(len(profiles))

        def approve_one(profile):
            close_old_connections()
            barrier.wait()
            for attempt in range(10):
                try:
                    updated = assign_consumer_feeder(profile, office, feeder, actor=admin)
                    return updated.consumer_number
                except Exception:
                    if attempt == 9:
                        raise
            raise RuntimeError("Failed to assign feeder")

        with ThreadPoolExecutor(max_workers=len(profiles)) as executor:
            numbers = list(executor.map(approve_one, profiles))

        self.assertEqual(len(set(numbers)), len(profiles))
        self.assertEqual(
            sorted(numbers),
            [f"{office.code}-F01-{i:07d}" for i in range(1, len(profiles) + 1)],
        )
