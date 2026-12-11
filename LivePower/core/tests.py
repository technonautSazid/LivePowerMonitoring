from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from accounts.models import RegistrationRequest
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
from .discovery import sync_discovered_models
from .discovery import MODEL_CONFIG


User = get_user_model()
TEST_PASSWORD = "StrongTemp!482"


class HeadquartersAndAreaOfficeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="phase3-admin",
            email="phase3-admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        cls.consumer = User.objects.create_user(
            username="phase3-consumer",
            email="phase3-consumer@example.com",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def create_organization(self, name="Faridpur Palli Bidyut Samiti"):
        defaults = (
            {"code": "FPBS", "sequence": 1}
            if name == "Faridpur Palli Bidyut Samiti"
            else {}
        )
        organization, _ = PBSOrganization.objects.get_or_create(
            name=name,
            defaults=defaults,
        )
        return organization

    def create_headquarters(self, organization=None, name="Faridpur PBS"):
        organization = organization or self.create_organization()
        return Headquarters.objects.create(
            organization=organization,
            name=name,
        )

    def test_administrator_can_create_headquarters(self):
        organization = self.create_organization()
        response = self.client.post(
            reverse("dashboard:headquarters"),
            {
                "organization": organization.pk,
                "name": "Faridpur Palli Bidyut Samiti (PBS)",
                "address": "Faridpur",
                "phone": "0631-12345",
                "email": "office@example.com",
                "description": "Main office",
                "is_active": "on",
            },
        )

        headquarters = Headquarters.objects.get()
        self.assertRedirects(
            response,
            reverse("dashboard:organization_detail", args=(organization.pk,)),
        )
        self.assertEqual(headquarters.code, "FPBS-HQ001")
        self.assertTrue(headquarters.is_active)

    def test_only_one_headquarters_can_be_created(self):
        first = self.create_organization("First PBS")
        self.create_headquarters(first, "First PBS")
        organization_two = PBSOrganization.objects.create(
            name="Second PBS",
            code="SPBS",
            sequence=2,
        )
        response = self.client.post(
            reverse("dashboard:headquarters"),
            {
                "organization": organization_two.pk,
                "name": "Second PBS",
                "is_active": "on",
            },
        )

        self.assertRedirects(
            response,
            reverse("dashboard:organization_detail", args=(organization_two.pk,)),
        )
        self.assertEqual(Headquarters.objects.count(), 2)
        self.assertTrue(Headquarters.objects.filter(name="Second PBS").exists())

    def test_headquarters_page_starts_with_blank_organization_and_name(self):
        response = self.client.get(reverse("dashboard:headquarters"))

        self.assertIsNone(response.context["headquarters"])
        self.assertIsNone(response.context["form"]["organization"].value())
        self.assertEqual(response.context["form"]["name"].value(), "")
        self.assertContains(response, '<option value="">Select a PBS organization</option>')

    def test_new_headquarters_form_does_not_preselect_organization_from_filter(self):
        organization = self.create_organization()

        response = self.client.get(
            reverse("dashboard:headquarters"),
            {"organization": organization.pk},
        )

        self.assertIsNone(response.context["headquarters"])
        self.assertIsNone(response.context["form"]["organization"].value())
        self.assertEqual(response.context["form"]["name"].value(), "")

    def test_selected_existing_headquarters_still_loads_its_saved_values(self):
        organization = self.create_organization()
        headquarters = self.create_headquarters(organization, "Existing Main Office")

        response = self.client.get(
            reverse("dashboard:headquarters"),
            {"organization": organization.pk},
        )

        self.assertEqual(response.context["headquarters"], headquarters)
        self.assertEqual(
            response.context["form"]["organization"].value(),
            organization.pk,
        )
        self.assertEqual(
            response.context["form"]["name"].value(),
            "Existing Main Office",
        )

    def test_area_office_codes_are_generated_and_preserved_on_rename(self):
        organization = self.create_organization()
        headquarters = self.create_headquarters(organization)
        saltha = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Saltha",
        )
        alfadanga = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Alfadanga",
        )

        self.assertEqual(saltha.code, "FPBS-SA00101")
        self.assertEqual(alfadanga.code, "FPBS-AL00102")

        saltha.name = "Saltha South"
        saltha.save()
        saltha.refresh_from_db()
        self.assertEqual(saltha.code, "FPBS-SA00101")

    def test_administrator_crud_and_toggle_area_office(self):
        headquarters = self.create_headquarters()
        create_response = self.client.post(
            reverse("dashboard:area_office_create"),
            {
                "headquarters": headquarters.pk,
                "name": "Faridpur Sadar",
                "address": "Sadar Road",
                "phone": "0631-55555",
                "email": "sadar@example.com",
                "description": "Sadar area office",
                "is_active": "on",
            },
        )
        office = AreaOffice.objects.get(name="Faridpur Sadar")
        self.assertRedirects(
            create_response,
            reverse("dashboard:area_office_detail", args=(office.pk,)),
        )
        self.assertEqual(office.code, "FPBS-FS00101")
        self.assertEqual(office.email, "sadar@example.com")

        update_response = self.client.post(
            reverse("dashboard:area_office_update", args=(office.pk,)),
            {
                "headquarters": headquarters.pk,
                "name": "Faridpur Sadar Updated",
                "address": "New Road",
                "phone": "0631-77777",
                "email": "updated@example.com",
                "description": "Updated",
                "is_active": "on",
            },
        )
        self.assertRedirects(
            update_response,
            reverse("dashboard:area_office_detail", args=(office.pk,)),
        )
        office.refresh_from_db()
        self.assertEqual(office.code, "FPBS-FS00101")
        self.assertEqual(office.email, "updated@example.com")

        self.assertContains(
            self.client.get(reverse("dashboard:area_office_detail", args=(office.pk,))),
            "updated@example.com",
        )
        area_office_list = self.client.get(reverse("dashboard:area_office_list"))
        self.assertContains(area_office_list, "updated@example.com")
        self.assertContains(
            area_office_list,
            reverse("dashboard:area_office_delete", args=(office.pk,)),
        )

        toggle_response = self.client.post(
            reverse("dashboard:area_office_toggle", args=(office.pk,))
        )
        self.assertRedirects(
            toggle_response,
            reverse("dashboard:area_office_detail", args=(office.pk,)),
        )
        office.refresh_from_db()
        self.assertFalse(office.is_active)


    def test_non_administrator_cannot_manage_organization(self):
        headquarters = self.create_headquarters()
        self.client.force_login(self.consumer)

        headquarters_response = self.client.get(reverse("dashboard:headquarters"))
        office_response = self.client.get(reverse("dashboard:area_office_list"))
        create_response = self.client.get(reverse("dashboard:area_office_create"))

        self.assertEqual(headquarters_response.status_code, 403)
        self.assertEqual(office_response.status_code, 403)
        self.assertEqual(create_response.status_code, 403)
        self.assertTrue(Headquarters.objects.filter(pk=headquarters.pk).exists())
        office = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Unauthorized Delete Office",
        )
        delete_response = self.client.post(
            reverse("dashboard:area_office_delete", args=(office.pk,))
        )
        self.assertEqual(delete_response.status_code, 403)
        self.assertTrue(AreaOffice.objects.filter(pk=office.pk).exists())

    def test_multiple_pbs_organizations_have_independent_hierarchies(self):
        faridpur, _ = PBSOrganization.objects.get_or_create(
            name="Faridpur Palli Bidyut Samiti",
            defaults={"code": "FPBS", "sequence": 1},
        )
        magura = PBSOrganization.objects.create(
            name="Magura Palli Bidyut Samiti",
            code="MPBS",
            sequence=2,
        )
        faridpur_hq = Headquarters.objects.create(
            organization=faridpur,
            name="Faridpur Headquarters",
        )
        magura_hq = Headquarters.objects.create(
            organization=magura,
            name="Magura Headquarters",
        )
        faridpur_office = AreaOffice.objects.create(
            headquarters=faridpur_hq,
            name="Saltha",
        )
        magura_office = AreaOffice.objects.create(
            headquarters=magura_hq,
            name="Sreepur",
        )

        self.assertEqual(faridpur_office.code, "FPBS-SA00101")
        self.assertEqual(magura_office.code, "MPBS-SR00101")
        self.assertEqual(
            faridpur_hq.organization.code,
            "FPBS",
        )
        self.assertEqual(
            magura_hq.organization.code,
            "MPBS",
        )

    def test_administrator_can_create_and_toggle_pbs_organization(self):
        create_response = self.client.post(
            reverse("dashboard:organization_create"),
            {
                "name": "Gazipur Palli Bidyut Samiti",
                "description": "Gazipur organization",
                "is_active": "on",
            },
        )
        organization = PBSOrganization.objects.get(
            name="Gazipur Palli Bidyut Samiti"
        )
        self.assertRedirects(
            create_response,
            reverse("dashboard:organization_detail", args=(organization.pk,)),
        )
        self.assertEqual(organization.code, "GPBS")

        toggle_response = self.client.post(
            reverse("dashboard:organization_toggle", args=(organization.pk,))
        )
        self.assertRedirects(
            toggle_response,
            reverse("dashboard:organization_detail", args=(organization.pk,)),
        )
        organization.refresh_from_db()
        self.assertFalse(organization.is_active)

    def test_organization_detail_links_to_area_office_creation_for_its_headquarters(self):
        organization = self.create_organization()
        headquarters = self.create_headquarters(organization)

        detail_response = self.client.get(
            reverse("dashboard:organization_detail", args=(organization.pk,))
        )
        create_url = reverse(
            "dashboard:organization_area_office_create",
            args=(organization.pk,),
        )
        self.assertContains(detail_response, create_url)

        create_response = self.client.get(create_url)
        self.assertEqual(
            create_response.context["organization"],
            organization,
        )
        self.assertEqual(create_response.context["headquarters"], headquarters)
        self.assertNotIn("headquarters", create_response.context["form"].fields)
        self.assertContains(create_response, organization.name)
        self.assertContains(create_response, headquarters.name)

    def test_organization_area_office_creation_ignores_submitted_parent_values(self):
        organization = self.create_organization()
        headquarters = self.create_headquarters(organization)
        other_organization = PBSOrganization.objects.create(
            name="Other Area Office PBS",
            code="OAPBS",
            sequence=2,
        )
        other_headquarters = Headquarters.objects.create(
            organization=other_organization,
            name="Other Headquarters",
        )
        create_url = reverse(
            "dashboard:organization_area_office_create",
            args=(organization.pk,),
        )

        response = self.client.post(
            f"{create_url}?organization={other_organization.pk}&headquarters={other_headquarters.pk}",
            {
                "name": "Scoped Area Office",
                "headquarters": other_headquarters.pk,
                "organization": other_organization.pk,
            },
        )

        office = AreaOffice.objects.get(name="Scoped Area Office")
        self.assertRedirects(
            response,
            reverse("dashboard:area_office_detail", args=(office.pk,)),
        )
        self.assertEqual(office.headquarters, headquarters)
        self.assertEqual(office.code, "FPBS-SA00101")

    def test_organization_area_office_creation_requires_active_headquarters(self):
        organization = self.create_organization()
        create_url = reverse(
            "dashboard:organization_area_office_create",
            args=(organization.pk,),
        )

        response = self.client.get(create_url, follow=True)

        self.assertContains(response, "needs an active Headquarters")
        self.assertEqual(AreaOffice.objects.count(), 0)

    def test_organization_detail_lists_its_offices_with_edit_and_delete_actions(self):
        organization = self.create_organization()
        headquarters = self.create_headquarters(organization)
        office = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Organization Detail Office",
            email="office@example.com",
        )
        another_organization = PBSOrganization.objects.create(
            name="Magura Palli Bidyut Samiti",
            code="MPBS",
            sequence=2,
        )
        another_headquarters = self.create_headquarters(
            another_organization,
            name="Magura Headquarters",
        )
        another_office = AreaOffice.objects.create(
            headquarters=another_headquarters,
            name="Other Organization Office",
        )

        response = self.client.get(
            reverse("dashboard:organization_detail", args=(organization.pk,))
        )
        self.assertContains(response, office.name)
        self.assertContains(response, office.email)
        self.assertNotContains(response, another_office.name)
        self.assertContains(
            response,
            reverse("dashboard:area_office_update", args=(office.pk,)),
        )
        self.assertContains(
            response,
            reverse("dashboard:area_office_delete", args=(office.pk,)),
        )

        delete_response = self.client.post(
            reverse("dashboard:area_office_delete", args=(office.pk,)),
            {"return_to": "organization_detail"},
        )
        self.assertRedirects(
            delete_response,
            reverse("dashboard:organization_detail", args=(organization.pk,)),
        )
        self.assertFalse(AreaOffice.objects.filter(pk=office.pk).exists())


class DynamicDatabaseManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="database-admin",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        cls.consumer = User.objects.create_user(
            username="database-consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )

    def setUp(self):
        sync_discovered_models()
        self.client.force_login(self.admin)

    def test_database_test_record_table_has_been_removed(self):
        self.assertNotIn(
            "core_databasetestrecord",
            connection.introspection.table_names(),
        )

    def test_registry_permissions_are_explicit_and_scoped(self):
        expected = {
            "accounts.User": (True, False, False, False, False),
            "core.AGMAreaOfficeAssignment": (True, False, False, False, False),
            "accounts.RegistrationRequest": (True, False, False, False, False),
            "core.PBSOrganization": (True, True, True, False, True),
            "core.Headquarters": (True, True, True, False, True),
            "core.AreaOffice": (True, True, True, False, False),
        }
        for model_key, permissions in expected.items():
            config = MODEL_CONFIG[model_key]
            actual = (
                config["allow_view"],
                config["allow_create"],
                config["allow_edit"],
                config["allow_delete"],
                config["allow_superuser_delete"],
            )
            with self.subTest(model=model_key):
                self.assertEqual(actual, permissions)

    def test_employee_database_is_read_only_and_excludes_authentication_secrets(self):
        employee = User.objects.create_user(
            username="database-engineer",
            password="SecretPassword!874",
            first_name="Rina",
            last_name="Akter",
            email="rina@example.com",
            role=User.Role.ELECTRICAL_ENGINEER,
            is_active=False,
        )
        model_key = "accounts.User"
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="accounts",
            model_name="User",
        )

        pending_index = self.client.get(reverse("dashboard:database_management"))
        self.assertContains(pending_index, "Employees / Users")
        self.assertContains(pending_index, "Pending Review")
        self.client.post(
            reverse("dashboard:discovered_model_approve", args=(entry.pk,))
        )

        listing = self.client.get(
            reverse("dashboard:database_table_list", args=(model_key,)),
            {
                "search": f"{employee.employee_id} Rina Akter",
                "role": User.Role.ELECTRICAL_ENGINEER,
                "status": "inactive",
            },
        )
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, employee.employee_id)
        self.assertContains(listing, "Rina Akter")
        self.assertContains(listing, employee.username)
        self.assertContains(listing, employee.email)
        self.assertContains(listing, "Electrical Engineer")
        self.assertContains(listing, "Inactive")
        self.assertContains(listing, "View only")
        self.assertNotContains(listing, "SecretPassword!874")
        self.assertNotContains(listing, employee.password)
        self.assertNotContains(listing, "last_login")
        self.assertNotContains(listing, "user_permissions")
        self.assertNotContains(listing, "Add record")
        self.assertNotContains(listing, "Edit")
        self.assertNotContains(listing, "Delete")

        detail = self.client.get(
            reverse(
                "dashboard:database_table_detail",
                args=(model_key, employee.pk),
            )
        )
        self.assertContains(detail, employee.employee_id)
        self.assertContains(detail, "Rina Akter")
        self.assertNotContains(detail, employee.password)

        self.assertEqual(
            self.client.get(
                reverse("dashboard:database_table_create", args=(model_key,))
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "dashboard:database_table_update",
                    args=(model_key, employee.pk),
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse(
                    "dashboard:database_table_delete",
                    args=(model_key, employee.pk),
                )
            ).status_code,
            403,
        )

    def test_office_assignment_database_shows_each_office_and_combines_filters(self):
        organization = PBSOrganization.objects.create(name="Database Assignment PBS")
        headquarters = Headquarters.objects.create(
            organization=organization,
            name="Database Assignment HQ",
        )
        first_office = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Database Assignment North",
        )
        second_office = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Database Assignment South",
        )
        employee = User.objects.create_user(
            username="database-manager",
            password="SecretPassword!875",
            first_name="Sadia",
            last_name="Rahman",
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        AGMAreaOfficeAssignment.objects.create(
            user=employee,
            area_office=first_office,
            assigned_by=self.admin,
            is_active=True,
        )
        AGMAreaOfficeAssignment.objects.create(
            user=employee,
            area_office=second_office,
            assigned_by=self.admin,
            is_active=False,
        )
        model_key = "core.AGMAreaOfficeAssignment"
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="core",
            model_name="AGMAreaOfficeAssignment",
        )
        self.client.post(
            reverse("dashboard:discovered_model_approve", args=(entry.pk,))
        )

        listing_url = reverse("dashboard:database_table_list", args=(model_key,))
        all_assignments = self.client.get(listing_url)
        self.assertContains(all_assignments, employee.employee_id)
        self.assertContains(all_assignments, "Sadia Rahman")
        self.assertContains(all_assignments, first_office.name)
        self.assertContains(all_assignments, first_office.code)
        self.assertContains(all_assignments, second_office.name)
        self.assertContains(all_assignments, second_office.code)
        self.assertContains(all_assignments, "Active")
        self.assertContains(all_assignments, "Inactive")
        self.assertNotContains(all_assignments, "SecretPassword!875")
        self.assertNotContains(all_assignments, employee.password)
        self.assertNotContains(all_assignments, "assigned_by")

        active_filter = self.client.get(
            listing_url,
            {
                "search": f"{employee.employee_id} Sadia Rahman",
                "role": User.Role.ASSISTANT_GENERAL_MANAGER,
                "area_office": first_office.pk,
                "office_code": first_office.code,
                "status": "active",
            },
        )
        self.assertEqual(active_filter.status_code, 200)
        self.assertEqual(len(active_filter.context["records"].object_list), 1)
        self.assertContains(active_filter, first_office.name)
        filtered_assignment = active_filter.context["records"].object_list[0]
        self.assertEqual(filtered_assignment.area_office_id, first_office.pk)

        inactive_filter = self.client.get(
            listing_url,
            {
                "employee_id": employee.employee_id,
                "area_office": second_office.pk,
                "office_code": second_office.code,
                "status": "inactive",
            },
        )
        self.assertEqual(len(inactive_filter.context["records"].object_list), 1)
        self.assertContains(inactive_filter, second_office.code)

        assignment = AGMAreaOfficeAssignment.objects.get(
            user=employee,
            area_office=first_office,
        )
        detail = self.client.get(
            reverse(
                "dashboard:database_table_detail",
                args=(model_key, assignment.pk),
            )
        )
        self.assertContains(detail, employee.employee_id)
        self.assertContains(detail, first_office.code)
        self.assertEqual(
            self.client.get(
                reverse("dashboard:database_table_create", args=(model_key,))
            ).status_code,
            403,
        )

    def test_database_employee_and_assignment_tables_require_admin_access(self):
        self.client.force_login(self.consumer)
        for model_key in ("accounts.User", "core.AGMAreaOfficeAssignment"):
            with self.subTest(model=model_key):
                self.assertEqual(
                    self.client.get(
                        reverse("dashboard:database_table_list", args=(model_key,))
                    ).status_code,
                    403,
                )

    def test_models_without_generic_delete_reject_delete_requests(self):
        organization = PBSOrganization.objects.create(name="Protected PBS")
        headquarters = Headquarters.objects.create(
            organization=organization,
            name="Protected PBS HQ",
        )
        area_office = AreaOffice.objects.create(
            headquarters=headquarters,
            name="Protected Area",
        )
        records = {
            "core.PBSOrganization": organization,
            "core.Headquarters": headquarters,
            "core.AreaOffice": area_office,
        }
        for model_key, record in records.items():
            entry = DiscoveredDatabaseModel.objects.get(
                app_label=model_key.split(".", 1)[0],
                model_name=model_key.split(".", 1)[1],
            )
            entry.status = DiscoveredDatabaseModel.Status.APPROVED
            entry.save(update_fields=("status", "updated_at"))
            response = self.client.post(
                reverse("dashboard:database_table_delete", args=(model_key, record.pk))
            )
            with self.subTest(model=model_key):
                self.assertEqual(response.status_code, 403)
                self.assertTrue(type(record).objects.filter(pk=record.pk).exists())
                listing = self.client.get(
                    reverse("dashboard:database_table_list", args=(model_key,))
                )
                self.assertContains(listing, "View")
                self.assertContains(listing, "Edit")
                self.assertNotContains(listing, ">Delete</button>")

    def test_registration_requests_are_view_only_in_frontend_and_backend(self):
        registration = RegistrationRequest.objects.create(
            full_name="History Applicant",
            username="history-applicant",
            email="history@example.com",
            phone_number="123456789",
            requested_role=User.Role.ELECTRICITY_CONSUMER,
        )
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="accounts",
            model_name="RegistrationRequest",
        )
        entry.status = DiscoveredDatabaseModel.Status.APPROVED
        entry.save(update_fields=("status", "updated_at"))
        model_key = "accounts.RegistrationRequest"

        listing = self.client.get(
            reverse("dashboard:database_table_list", args=(model_key,))
        )
        self.assertContains(listing, "History Applicant")
        self.assertContains(listing, "View")
        self.assertNotContains(listing, "Add record")
        self.assertNotContains(listing, "Edit")
        self.assertNotContains(listing, "Delete")

        detail = self.client.get(
            reverse("dashboard:database_table_detail", args=(model_key, registration.pk))
        )
        self.assertContains(detail, "History Applicant")
        self.assertEqual(
            self.client.get(
                reverse("dashboard:database_table_create", args=(model_key,))
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "dashboard:database_table_update",
                    args=(model_key, registration.pk),
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse(
                    "dashboard:database_table_delete",
                    args=(model_key, registration.pk),
                )
            ).status_code,
            403,
        )
        self.assertTrue(RegistrationRequest.objects.filter(pk=registration.pk).exists())

    def test_protected_organization_delete_requires_superuser(self):
        organization = PBSOrganization.objects.create(name="Restricted PBS")
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="core",
            model_name="PBSOrganization",
        )
        entry.status = DiscoveredDatabaseModel.Status.APPROVED
        entry.save(update_fields=("status", "updated_at"))
        url = reverse("dashboard:protected_organization_delete", args=(organization.pk,))

        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertTrue(PBSOrganization.objects.filter(pk=organization.pk).exists())

        superuser = User.objects.create_superuser(
            username="protected-delete-admin",
            email="protected-delete@example.com",
            password=TEST_PASSWORD,
        )
        self.client.force_login(superuser)
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url)
        self.assertRedirects(
            response,
            reverse("dashboard:database_table_list", args=("core.PBSOrganization",)),
        )
        self.assertFalse(PBSOrganization.objects.filter(pk=organization.pk).exists())

        linked_organization = PBSOrganization.objects.create(name="Linked PBS")
        Headquarters.objects.create(
            organization=linked_organization,
            name="Linked PBS Headquarters",
        )
        protected_url = reverse(
            "dashboard:protected_organization_delete",
            args=(linked_organization.pk,),
        )
        protected_response = self.client.post(protected_url, follow=True)
        self.assertContains(
            protected_response,
            "cannot be deleted while it has protected headquarters",
        )
        self.assertTrue(
            PBSOrganization.objects.filter(pk=linked_organization.pk).exists()
        )

    def test_headquarters_delete_is_superuser_only_and_protects_area_offices(self):
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="core",
            model_name="Headquarters",
        )
        entry.status = DiscoveredDatabaseModel.Status.APPROVED
        entry.save(update_fields=("status", "updated_at"))
        organization = PBSOrganization.objects.create(name="Database HQ Delete PBS")
        headquarters = Headquarters.objects.create(
            organization=organization,
            name="Database HQ",
        )
        model_key = "core.Headquarters"
        delete_url = reverse(
            "dashboard:protected_headquarters_delete",
            args=(headquarters.pk,),
        )

        listing = self.client.get(
            reverse("dashboard:database_table_list", args=(model_key,))
        )
        self.assertNotContains(listing, "Protected delete")
        self.assertEqual(self.client.get(delete_url).status_code, 403)
        self.assertEqual(self.client.post(delete_url).status_code, 403)
        self.assertTrue(Headquarters.objects.filter(pk=headquarters.pk).exists())

        superuser = User.objects.create_superuser(
            username="headquarters-delete-admin",
            email="headquarters-delete@example.com",
            password=TEST_PASSWORD,
        )
        self.client.force_login(superuser)
        listing = self.client.get(
            reverse("dashboard:database_table_list", args=(model_key,))
        )
        self.assertContains(listing, "Protected delete")
        self.assertContains(listing, delete_url)
        detail = self.client.get(
            reverse("dashboard:database_table_detail", args=(model_key, headquarters.pk))
        )
        self.assertContains(detail, "Protected delete")
        self.assertContains(self.client.get(delete_url), "Permanently delete headquarters")

        response = self.client.post(delete_url)
        self.assertRedirects(
            response,
            reverse("dashboard:database_table_list", args=(model_key,)),
        )
        self.assertFalse(Headquarters.objects.filter(pk=headquarters.pk).exists())

        protected_organization = PBSOrganization.objects.create(
            name="Protected Database HQ PBS"
        )
        protected_headquarters = Headquarters.objects.create(
            organization=protected_organization,
            name="Headquarters with offices",
        )
        area_office = AreaOffice.objects.create(
            headquarters=protected_headquarters,
            name="Dependent Database Office",
        )
        protected_url = reverse(
            "dashboard:protected_headquarters_delete",
            args=(protected_headquarters.pk,),
        )
        blocked_response = self.client.post(protected_url, follow=True)
        self.assertContains(
            blocked_response,
            "cannot be deleted while area offices depend on it",
        )
        self.assertTrue(
            Headquarters.objects.filter(pk=protected_headquarters.pk).exists()
        )
        self.assertTrue(AreaOffice.objects.filter(pk=area_office.pk).exists())

    def test_non_administrator_cannot_approve_or_manage_database(self):
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="core",
            model_name="PBSOrganization",
        )
        self.client.force_login(self.consumer)
        response = self.client.get(reverse("dashboard:database_management"))
        approve = self.client.post(
            reverse("dashboard:discovered_model_approve", args=(entry.pk,))
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(approve.status_code, 403)
        entry.refresh_from_db()
        self.assertEqual(entry.status, DiscoveredDatabaseModel.Status.PENDING)


class SubstationFeederAndAssignmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="network-admin",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )
        cls.manager = User.objects.create_user(
            username="network-manager",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        cls.engineer = User.objects.create_user(
            username="network-engineer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICAL_ENGINEER,
        )
        cls.consumer = User.objects.create_user(
            username="network-consumer",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICITY_CONSUMER,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_dashboard_renders_zero_hierarchy_statistics(self):
        response = self.client.get(reverse("dashboard:admin"))
        self.assertContains(response, '<span class="metric-label">Substations</span>')
        self.assertContains(response, '<strong class="metric-value">0</strong>')
        self.assertContains(response, "0 active")

    def create_area_office(self, name, code, sequence):
        organization_name = (
            "Faridpur Palli Bidyut Samiti"
            if code == "FPBS"
            else f"{name} PBS"
        )
        organization, _ = PBSOrganization.objects.get_or_create(
            code=code,
            defaults={"name": organization_name, "sequence": sequence},
        )
        headquarters, _ = Headquarters.objects.get_or_create(
            organization=organization,
            defaults={"name": f"{name} Headquarters"},
        )
        return AreaOffice.objects.create(
            headquarters=headquarters,
            name=name,
        )

    def test_substation_and_feeder_crud_generate_stable_hierarchical_codes(self):
        area_office = self.create_area_office("Saltha", "FPBS", 1)
        other_area_office = self.create_area_office("Sreepur", "MPBS", 2)

        substation_form = self.client.get(
            f"{reverse('dashboard:substation_create')}?area_office={area_office.pk}"
        )
        self.assertEqual(
            substation_form.context["form"]["organization"].value(),
            area_office.headquarters.organization_id,
        )
        self.assertEqual(
            substation_form.context["form"]["headquarters"].value(),
            area_office.headquarters_id,
        )
        self.assertEqual(
            substation_form.context["form"]["area_office"].value(),
            area_office.pk,
        )
        substation_response = self.client.post(
            reverse("dashboard:substation_create"),
            {
                "organization": area_office.headquarters.organization_id,
                "headquarters": area_office.headquarters_id,
                "area_office": area_office.pk,
                "name": "Saltha East",
                "address": "East Road",
                "phone": "0631-11111",
                "email": "east@example.com",
                "description": "East substation",
                "is_active": "on",
            },
        )
        substation = Substation.objects.get(name="Saltha East")
        self.assertRedirects(
            substation_response,
            reverse("dashboard:substation_detail", args=(substation.pk,)),
        )
        self.assertEqual(substation.code, "FPBS-SA00101-SS01")

        second_substation = Substation.objects.create(
            area_office=area_office,
            name="Saltha West",
        )
        self.assertEqual(second_substation.code, "FPBS-SA00101-SS02")

        update_response = self.client.post(
            reverse("dashboard:substation_update", args=(substation.pk,)),
            {
                "name": "Saltha East Updated",
                "address": "Updated Road",
                "phone": "0631-22222",
                "email": "updated@example.com",
                "description": "Updated substation",
                "is_active": "on",
            },
        )
        self.assertRedirects(
            update_response,
            reverse("dashboard:substation_detail", args=(substation.pk,)),
        )
        substation.refresh_from_db()
        self.assertEqual(substation.code, "FPBS-SA00101-SS01")
        self.assertEqual(substation.name, "Saltha East Updated")
        self.assertContains(
            self.client.get(reverse("dashboard:substations") + "?search=East+Updated"),
            substation.code,
        )

        deactivate_substation = self.client.post(
            reverse("dashboard:substation_toggle", args=(substation.pk,))
        )
        self.assertRedirects(
            deactivate_substation,
            reverse("dashboard:substation_detail", args=(substation.pk,)),
        )
        substation.refresh_from_db()
        self.assertFalse(substation.is_active)

        feeder_form = self.client.get(
            f"{reverse('dashboard:feeder_create')}?substation={second_substation.pk}"
        )
        self.assertEqual(
            feeder_form.context["form"]["organization"].value(),
            area_office.headquarters.organization_id,
        )
        self.assertEqual(
            feeder_form.context["form"]["headquarters"].value(),
            area_office.headquarters_id,
        )
        self.assertEqual(
            feeder_form.context["form"]["area_office"].value(),
            area_office.pk,
        )
        self.assertEqual(
            feeder_form.context["form"]["substation"].value(),
            second_substation.pk,
        )
        feeder_response = self.client.post(
            reverse("dashboard:feeder_create"),
            {
                "organization": area_office.headquarters.organization_id,
                "headquarters": area_office.headquarters_id,
                "area_office": area_office.pk,
                "substation": second_substation.pk,
                "name": "North Feeder",
                "description": "North route",
                "is_active": "on",
            },
        )
        feeder = Feeder.objects.get(name="North Feeder")
        self.assertRedirects(
            feeder_response,
            reverse("dashboard:feeder_detail", args=(feeder.pk,)),
        )
        self.assertEqual(feeder.code, "FPBS-SA00101-SS02-F01")
        second_feeder = Feeder.objects.create(
            substation=second_substation,
            name="South Feeder",
        )
        self.assertEqual(second_feeder.code, "FPBS-SA00101-SS02-F02")

        feeder_update_response = self.client.post(
            reverse("dashboard:feeder_update", args=(feeder.pk,)),
            {"name": "North Feeder Updated", "description": "Changed", "is_active": "on"},
        )
        self.assertRedirects(
            feeder_update_response,
            reverse("dashboard:feeder_detail", args=(feeder.pk,)),
        )
        feeder.refresh_from_db()
        self.assertEqual(feeder.code, "FPBS-SA00101-SS02-F01")
        self.assertContains(
            self.client.get(reverse("dashboard:feeders") + "?search=North+Feeder+Updated"),
            feeder.code,
        )

        deactivate_feeder = self.client.post(
            reverse("dashboard:feeder_toggle", args=(feeder.pk,))
        )
        self.assertRedirects(
            deactivate_feeder,
            reverse("dashboard:feeder_detail", args=(feeder.pk,)),
        )
        feeder.refresh_from_db()
        self.assertFalse(feeder.is_active)

        with self.assertRaises(ValidationError):
            substation.area_office = other_area_office
            substation.save()
        with self.assertRaises(ProtectedError):
            second_substation.delete()
        with self.assertRaises(ProtectedError):
            area_office.delete()

    def test_hierarchy_option_endpoints_return_only_active_children(self):
        area_office = self.create_area_office("Cascade Active Office", "FPBS", 1)
        substation = Substation.objects.create(
            area_office=area_office,
            name="Cascade Active Substation",
        )
        inactive_office = AreaOffice.objects.create(
            headquarters=area_office.headquarters,
            name="Cascade Inactive Office",
            is_active=False,
        )
        inactive_substation = Substation.objects.create(
            area_office=area_office,
            name="Cascade Inactive Substation",
            is_active=False,
        )
        inactive_headquarters_organization = PBSOrganization.objects.create(
            name="Inactive Headquarters PBS",
            code="IHQ",
            sequence=80,
            is_active=True,
        )
        inactive_headquarters = Headquarters.objects.create(
            organization=inactive_headquarters_organization,
            name="Inactive Cascade Headquarters",
            is_active=False,
        )
        inactive_headquarters_office = AreaOffice.objects.create(
            headquarters=inactive_headquarters,
            name="Inactive Headquarters Office",
        )
        inactive_organization = PBSOrganization.objects.create(
            name="Inactive Cascade Organization",
            code="ICO",
            sequence=81,
            is_active=False,
        )
        inactive_organization_headquarters = Headquarters.objects.create(
            organization=inactive_organization,
            name="Inactive Organization Headquarters",
        )
        inactive_organization_office = AreaOffice.objects.create(
            headquarters=inactive_organization_headquarters,
            name="Inactive Organization Office",
        )
        empty_organization = PBSOrganization.objects.create(
            name="No Headquarters PBS",
            code="NHO",
            sequence=82,
        )
        empty_area_organization = PBSOrganization.objects.create(
            name="No Offices PBS",
            code="NOPS",
            sequence=83,
        )
        empty_headquarters = Headquarters.objects.create(
            organization=empty_area_organization,
            name="No Area Offices Headquarters",
        )
        empty_substation_organization = PBSOrganization.objects.create(
            name="No Substations PBS",
            code="NSOPS",
            sequence=84,
        )
        empty_substation_headquarters = Headquarters.objects.create(
            organization=empty_substation_organization,
            name="No Substations Headquarters",
        )
        empty_area_office = AreaOffice.objects.create(
            headquarters=empty_substation_headquarters,
            name="No Substations Office",
        )

        organization_response = self.client.get(
            reverse("dashboard:substation_create")
        )
        substation_form = organization_response.context["form"]
        self.assertFalse(substation_form.fields["organization"].widget.attrs.get("disabled"))
        self.assertTrue(substation_form.fields["headquarters"].widget.attrs["disabled"])
        self.assertTrue(substation_form.fields["area_office"].widget.attrs["disabled"])
        organization_ids = set(
            substation_form.fields["organization"].queryset.values_list("pk", flat=True)
        )
        self.assertIn(area_office.headquarters.organization_id, organization_ids)
        self.assertNotIn(inactive_organization.pk, organization_ids)
        feeder_form_response = self.client.get(reverse("dashboard:feeder_create"))
        feeder_form = feeder_form_response.context["form"]
        self.assertFalse(feeder_form.fields["organization"].widget.attrs.get("disabled"))
        for field_name in ("headquarters", "area_office", "substation"):
            self.assertTrue(feeder_form.fields[field_name].widget.attrs["disabled"])

        headquarters_response = self.client.get(
            reverse("dashboard:hierarchy_headquarters_options"),
            {"organization_id": area_office.headquarters.organization_id},
        )
        self.assertEqual(
            headquarters_response.json()["options"],
            [
                {
                    "id": area_office.headquarters_id,
                    "text": (
                        f"{area_office.headquarters.name} "
                        f"({area_office.headquarters.code})"
                    ),
                }
            ],
        )
        self.assertNotIn(
            inactive_headquarters.pk,
            [
                option["id"]
                for option in self.client.get(
                    reverse("dashboard:hierarchy_headquarters_options"),
                    {"organization_id": inactive_headquarters_organization.pk},
                ).json()["options"]
            ],
        )
        self.assertEqual(
            self.client.get(
                reverse("dashboard:hierarchy_headquarters_options"),
                {"organization_id": inactive_organization.pk},
            ).json()["options"],
            [],
        )
        no_headquarters = self.client.get(
            reverse("dashboard:hierarchy_headquarters_options"),
            {"organization_id": empty_organization.pk},
        ).json()
        self.assertEqual(no_headquarters["options"], [])
        self.assertIn("No active Headquarters", no_headquarters["message"])

        area_office_response = self.client.get(
            reverse("dashboard:hierarchy_area_office_options"),
            {"headquarters_id": area_office.headquarters_id},
        )
        self.assertEqual(
            [option["id"] for option in area_office_response.json()["options"]],
            [area_office.pk],
        )
        self.assertNotIn(
            inactive_office.pk,
            [option["id"] for option in area_office_response.json()["options"]],
        )

        substation_response = self.client.get(
            reverse("dashboard:hierarchy_substation_options"),
            {"area_office_id": area_office.pk},
        )
        self.assertEqual(
            [option["id"] for option in substation_response.json()["options"]],
            [substation.pk],
        )
        self.assertNotIn(
            inactive_substation.pk,
            [option["id"] for option in substation_response.json()["options"]],
        )
        self.assertEqual(
            self.client.get(
                reverse("dashboard:hierarchy_area_office_options"),
                {"headquarters_id": inactive_headquarters.pk},
            ).json()["options"],
            [],
        )
        no_area_offices = self.client.get(
            reverse("dashboard:hierarchy_area_office_options"),
            {"headquarters_id": empty_headquarters.pk},
        ).json()
        self.assertEqual(no_area_offices["options"], [])
        self.assertIn("No active Area Offices", no_area_offices["message"])
        no_substations = self.client.get(
            reverse("dashboard:hierarchy_substation_options"),
            {"area_office_id": empty_area_office.pk},
        ).json()
        self.assertEqual(no_substations["options"], [])
        self.assertIn("No active Substations", no_substations["message"])
        for office, name in (
            (inactive_headquarters_office, "Inactive Headquarters Child"),
            (inactive_organization_office, "Inactive Organization Child"),
        ):
            with self.subTest(inactive_parent=name):
                response = self.client.post(
                    reverse("dashboard:substation_create"),
                    {
                        "organization": office.headquarters.organization_id,
                        "headquarters": office.headquarters_id,
                        "area_office": office.pk,
                        "name": name,
                        "is_active": "on",
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertFalse(Substation.objects.filter(name=name).exists())

    def test_cascading_forms_reject_mismatched_and_inactive_parents(self):
        office_one = self.create_area_office("Cascade First Office", "FPBS", 1)
        office_two = self.create_area_office("Cascade Second Office", "MPBS", 2)
        substation_two = Substation.objects.create(
            area_office=office_two,
            name="Cascade Other Substation",
        )

        mismatched_substation = self.client.post(
            reverse("dashboard:substation_create"),
            {
                "organization": office_one.headquarters.organization_id,
                "headquarters": office_one.headquarters_id,
                "area_office": office_two.pk,
                "name": "Forged Parent Substation",
                "is_active": "on",
            },
        )
        self.assertEqual(mismatched_substation.status_code, 200)
        self.assertTrue(
            mismatched_substation.context["form"]["area_office"].errors
        )
        self.assertFalse(
            Substation.objects.filter(name="Forged Parent Substation").exists()
        )

        mismatched_feeder = self.client.post(
            reverse("dashboard:feeder_create"),
            {
                "organization": office_one.headquarters.organization_id,
                "headquarters": office_one.headquarters_id,
                "area_office": office_one.pk,
                "substation": substation_two.pk,
                "name": "Forged Parent Feeder",
                "is_active": "on",
            },
        )
        self.assertEqual(mismatched_feeder.status_code, 200)
        self.assertTrue(mismatched_feeder.context["form"]["substation"].errors)
        self.assertFalse(Feeder.objects.filter(name="Forged Parent Feeder").exists())

        inactive_office = AreaOffice.objects.create(
            headquarters=office_one.headquarters,
            name="Cascade Disabled Office",
            is_active=False,
        )
        inactive_substation = Substation.objects.create(
            area_office=office_one,
            name="Cascade Disabled Substation",
            is_active=False,
        )
        inactive_area_response = self.client.post(
            reverse("dashboard:substation_create"),
            {
                "organization": office_one.headquarters.organization_id,
                "headquarters": office_one.headquarters_id,
                "area_office": inactive_office.pk,
                "name": "Inactive Parent Substation",
                "is_active": "on",
            },
        )
        self.assertEqual(inactive_area_response.status_code, 200)
        self.assertTrue(inactive_area_response.context["form"]["area_office"].errors)
        self.assertFalse(
            Substation.objects.filter(name="Inactive Parent Substation").exists()
        )

        inactive_substation_response = self.client.post(
            reverse("dashboard:feeder_create"),
            {
                "organization": office_one.headquarters.organization_id,
                "headquarters": office_one.headquarters_id,
                "area_office": office_one.pk,
                "substation": inactive_substation.pk,
                "name": "Inactive Parent Feeder",
                "is_active": "on",
            },
        )
        self.assertEqual(inactive_substation_response.status_code, 200)
        self.assertTrue(
            inactive_substation_response.context["form"]["substation"].errors
        )
        self.assertFalse(Feeder.objects.filter(name="Inactive Parent Feeder").exists())

    def test_hierarchy_option_endpoints_enforce_scope_and_authorization(self):
        assigned_office = self.create_area_office("Cascade Assigned Office", "FPBS", 1)
        outside_office = self.create_area_office("Cascade Outside Office", "MPBS", 2)
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=assigned_office,
            assigned_by=self.admin,
        )
        self.client.force_login(self.manager)

        outside_headquarters_response = self.client.get(
            reverse("dashboard:hierarchy_headquarters_options"),
            {
                "organization_id": outside_office.headquarters.organization_id,
            },
        )
        self.assertEqual(outside_headquarters_response.json()["options"], [])
        self.assertEqual(
            self.client.get(
                reverse("dashboard:hierarchy_area_office_options"),
                {"headquarters_id": outside_office.headquarters_id},
            ).json()["options"],
            [],
        )
        unauthorized_substation = self.client.post(
            reverse("dashboard:substation_create"),
            {
                "organization": outside_office.headquarters.organization_id,
                "headquarters": outside_office.headquarters_id,
                "area_office": outside_office.pk,
                "name": "Out of Scope Substation",
                "is_active": "on",
            },
        )
        self.assertEqual(unauthorized_substation.status_code, 200)
        self.assertFalse(
            Substation.objects.filter(name="Out of Scope Substation").exists()
        )

        self.client.force_login(self.consumer)
        for route_name in (
            "dashboard:hierarchy_headquarters_options",
            "dashboard:hierarchy_area_office_options",
            "dashboard:hierarchy_substation_options",
        ):
            with self.subTest(route=route_name):
                self.assertEqual(self.client.get(reverse(route_name)).status_code, 403)

    def test_agm_dgm_and_gm_can_receive_existing_area_office_assignments(self):
        office = self.create_area_office("Management Roles Office", "FPBS", 1)
        roles = (
            User.Role.ASSISTANT_GENERAL_MANAGER,
            User.Role.DEPUTY_GENERAL_MANAGER,
            User.Role.GENERAL_MANAGER,
        )
        for index, role in enumerate(roles):
            user = User.objects.create_user(
                username=f"management-officer-{index}",
                password=TEST_PASSWORD,
                role=role,
            )
            assignment = AGMAreaOfficeAssignment(
                user=user,
                area_office=office,
                assigned_by=self.admin,
            )
            assignment.full_clean()
            assignment.save()
        self.assertEqual(AGMAreaOfficeAssignment.objects.filter(area_office=office).count(), 3)

    def test_admin_assigns_multiple_offices_and_assignment_roles_are_validated(self):
        office_one = self.create_area_office("Saltha", "FPBS", 1)
        office_two = AreaOffice.objects.create(
            headquarters=office_one.headquarters,
            name="Saltha South",
        )
        office_three = self.create_area_office("Sreepur", "MPBS", 2)
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )
        self.assertContains(
            self.client.get(reverse("dashboard:assignment_home")),
            "AGM / DGM / GM assignments",
        )
        unselected_response = self.client.get(assignment_url)
        self.assertContains(unselected_response, "Main Office (Headquarters)")
        self.assertNotContains(unselected_response, "Assigned Area Offices")

        selected_headquarters_response = self.client.get(
            assignment_url,
            {"headquarters": office_one.headquarters_id},
        )
        self.assertContains(selected_headquarters_response, "Saltha")
        self.assertContains(selected_headquarters_response, "Saltha South")
        self.assertNotContains(selected_headquarters_response, "Sreepur (MPBS-SR00101)")

        first_assignment_payload = {
            "headquarters": office_one.headquarters_id,
            "area_offices": [office_one.pk, office_two.pk],
        }
        response = self.client.post(assignment_url, first_assignment_payload)
        self.assertTrue(response.context["assignment_warnings"])
        response = self.client.post(
            assignment_url,
            {
                **first_assignment_payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": response.context[
                    "assignment_confirmation"
                ],
            },
        )
        self.assertRedirects(response, reverse("dashboard:assignment_home"))
        second_assignment_payload = {
            "headquarters": office_three.headquarters_id,
            "area_offices": [office_three.pk],
        }
        response = self.client.post(assignment_url, second_assignment_payload)
        self.assertTrue(response.context["assignment_warnings"])
        response = self.client.post(
            assignment_url,
            {
                **second_assignment_payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": response.context[
                    "assignment_confirmation"
                ],
            },
        )
        self.assertRedirects(response, reverse("dashboard:assignment_home"))
        self.assertSetEqual(
            set(
                AGMAreaOfficeAssignment.objects.filter(
                    user=self.manager,
                    is_active=True,
                ).values_list("area_office_id", flat=True)
            ),
            {office_one.pk, office_two.pk, office_three.pk},
        )
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=office_one,
                assigned_by=self.admin,
            ).exists()
        )
        forged_assignment = self.client.post(
            assignment_url,
            {
                "headquarters": office_one.headquarters_id,
                "area_offices": [office_three.pk],
            },
        )
        self.assertEqual(forged_assignment.status_code, 200)
        self.assertSetEqual(
            set(
                AGMAreaOfficeAssignment.objects.filter(
                    user=self.manager,
                    is_active=True,
                ).values_list("area_office_id", flat=True)
            ),
            {office_one.pk, office_two.pk, office_three.pk},
        )
        clear_headquarters_assignments = self.client.post(
            assignment_url,
            {"headquarters": office_one.headquarters_id, "area_offices": []},
        )
        self.assertRedirects(
            clear_headquarters_assignments,
            reverse("dashboard:assignment_home"),
        )
        self.assertSetEqual(
            set(
                AGMAreaOfficeAssignment.objects.filter(
                    user=self.manager,
                    is_active=True,
                ).values_list("area_office_id", flat=True)
            ),
            {office_three.pk},
        )

        invalid_assignment = AGMAreaOfficeAssignment(
            user=self.engineer,
            area_office=office_one,
        )
        with self.assertRaises(ValidationError):
            invalid_assignment.full_clean()

        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(assignment_url).status_code, 403)

    def test_assignment_home_shows_offices_and_warns_for_multiple_offices(self):
        office_one = self.create_area_office("Saltha", "FPBS", 1)
        office_two = AreaOffice.objects.create(
            headquarters=office_one.headquarters,
            name="Saltha South",
        )
        assignment_url = reverse("dashboard:assignment_home")

        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office_one,
            assigned_by=self.admin,
        )
        single_assignment_response = self.client.get(assignment_url)
        self.assertContains(single_assignment_response, office_one.name)
        self.assertNotContains(
            single_assignment_response,
            "bi-exclamation-triangle-fill",
        )

        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office_two,
            assigned_by=self.admin,
        )
        multiple_assignment_response = self.client.get(assignment_url)
        self.assertContains(multiple_assignment_response, office_one.name)
        self.assertContains(multiple_assignment_response, office_two.name)
        self.assertContains(
            multiple_assignment_response,
            "bi-exclamation-triangle-fill",
        )

    def test_shared_area_office_warning_requires_explicit_confirmation(self):
        office = self.create_area_office("Conflict Office", "FPBS", 1)
        target_manager = User.objects.create_user(
            username="second-conflict-manager",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
        )
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(target_manager.pk,),
        )
        payload = {
            "headquarters": office.headquarters_id,
            "area_offices": [office.pk],
        }

        warning_response = self.client.post(assignment_url, payload)

        self.assertEqual(warning_response.status_code, 200)
        self.assertContains(warning_response, "is assigned to multiple officers")
        self.assertContains(warning_response, office.name)
        self.assertContains(warning_response, self.manager.employee_id)
        self.assertContains(warning_response, target_manager.employee_id)
        self.assertContains(warning_response, "Confirm Assignment")
        self.assertContains(warning_response, "Cancel")
        self.assertFalse(
            AGMAreaOfficeAssignment.objects.filter(
                user=target_manager,
                area_office=office,
                is_active=True,
            ).exists()
        )

        confirmed_response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(
            confirmed_response,
            reverse("dashboard:assignment_home"),
        )
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=office,
                is_active=True,
            ).exists()
        )
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=target_manager,
                area_office=office,
                is_active=True,
            ).exists()
        )
        self.assertContains(
            self.client.get(reverse("dashboard:assignment_home")),
            "bi-exclamation-triangle-fill",
        )

    def test_multiple_offices_warning_lists_existing_assignments_before_confirmation(self):
        selected_office = self.create_area_office("Selected Office", "FPBS", 1)
        existing_office = self.create_area_office("Existing Office", "MPBS", 2)
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=existing_office,
            assigned_by=self.admin,
        )
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )
        payload = {
            "headquarters": selected_office.headquarters_id,
            "area_offices": [selected_office.pk],
        }

        warning_response = self.client.post(assignment_url, payload)

        self.assertContains(
            warning_response,
            "already has active access and is being assigned another Area Office",
        )
        self.assertContains(warning_response, selected_office.name)
        self.assertContains(warning_response, selected_office.code)
        self.assertContains(warning_response, existing_office.name)
        self.assertContains(warning_response, existing_office.code)
        self.assertContains(warning_response, self.manager.employee_id)
        self.assertFalse(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=selected_office,
                is_active=True,
            ).exists()
        )

        confirmed_response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(
            confirmed_response,
            reverse("dashboard:assignment_home"),
        )
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=selected_office,
                is_active=True,
            ).exists()
        )
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=existing_office,
                is_active=True,
            ).exists()
        )

    def test_changed_conflict_requires_reviewing_updated_warning(self):
        selected_office = self.create_area_office("Review Office", "FPBS", 1)
        existing_office = self.create_area_office("Existing Review Office", "MPBS", 2)
        changed_office = self.create_area_office("New Review Office", "TPBS", 3)
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=existing_office,
            assigned_by=self.admin,
        )
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )
        payload = {
            "headquarters": selected_office.headquarters_id,
            "area_offices": [selected_office.pk],
        }
        warning_response = self.client.post(assignment_url, payload)
        stale_confirmation = warning_response.context["assignment_confirmation"]

        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=changed_office,
            assigned_by=self.admin,
        )
        stale_response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": stale_confirmation,
            },
        )

        self.assertContains(
            stale_response,
            "Assignment details have changed. Review the current warnings",
        )
        self.assertContains(stale_response, changed_office.name)
        self.assertFalse(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=selected_office,
                is_active=True,
            ).exists()
        )

    def test_multiple_office_warning_detects_existing_assignment_omitted_from_post(self):
        existing_office = self.create_area_office("Existing Same HQ", "FPBS", 1)
        selected_office = AreaOffice.objects.create(
            headquarters=existing_office.headquarters,
            name="New Same HQ",
        )
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=existing_office,
            assigned_by=self.admin,
        )
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )

        warning_response = self.client.post(
            assignment_url,
            {
                "headquarters": existing_office.headquarters_id,
                "area_offices": [selected_office.pk],
            },
        )

        self.assertContains(warning_response, existing_office.name)
        self.assertContains(warning_response, existing_office.code)
        self.assertContains(warning_response, selected_office.name)
        self.assertContains(warning_response, selected_office.code)
        self.assertFalse(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=selected_office,
                is_active=True,
            ).exists()
        )

    def test_unassign_deactivates_assignment_and_preserves_history(self):
        office = self.create_area_office("Unassign Office", "FPBS", 1)
        assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
        )
        unassign_url = reverse(
            "dashboard:agm_area_office_assignment_unassign",
            args=(self.manager.pk, assignment.pk),
        )

        response = self.client.post(unassign_url, follow=True)

        self.assertRedirects(
            response,
            f"{reverse('dashboard:agm_area_office_assignments', args=(self.manager.pk,))}"
            f"?headquarters={office.headquarters_id}",
        )
        assignment.refresh_from_db()
        self.manager.refresh_from_db()
        office.refresh_from_db()
        self.assertFalse(assignment.is_active)
        self.assertEqual(assignment.end_date, timezone.localdate())
        self.assertEqual(assignment.released_by, self.admin)
        self.assertEqual(assignment.assigned_by, self.admin)
        self.assertTrue(self.manager.is_active)
        self.assertTrue(office.is_active)
        self.assertContains(response, "Inactive")
        self.assertContains(response, "Reactivate")
        self.assertEqual(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=office,
            ).count(),
            1,
        )

    def test_inactive_assignment_can_be_reactivated_without_duplicate(self):
        office = self.create_area_office("Reactivate Office", "FPBS", 1)
        assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
            is_active=False,
        )
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )
        history_response = self.client.get(
            assignment_url,
            {"headquarters": office.headquarters_id},
        )
        self.assertContains(history_response, "Inactive")
        self.assertContains(history_response, "Reactivate")

        reactivation_response = self.client.get(
            assignment_url,
            {
                "headquarters": office.headquarters_id,
                "reactivate": office.pk,
            },
        )
        self.assertEqual(
            reactivation_response.context["form"]["area_offices"].value(),
            [office.pk],
        )
        response = self.client.post(
            assignment_url,
            {
                "headquarters": office.headquarters_id,
                "area_offices": [office.pk],
            },
        )

        self.assertRedirects(response, reverse("dashboard:assignment_home"))
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)
        self.assertIsNone(assignment.start_date)
        self.assertEqual(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=office,
                is_active=True,
            ).count(),
            1,
        )
        self.assertEqual(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=office,
            ).count(),
            2,
        )

    def test_inactive_assignment_does_not_trigger_active_conflict_warning(self):
        office = self.create_area_office("Inactive Conflict Office", "FPBS", 1)
        target_manager = User.objects.create_user(
            username="inactive-conflict-manager",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
            is_active=False,
        )

        response = self.client.post(
            reverse(
                "dashboard:agm_area_office_assignments",
                args=(target_manager.pk,),
            ),
            {
                "headquarters": office.headquarters_id,
                "area_offices": [office.pk],
            },
        )

        self.assertRedirects(response, reverse("dashboard:assignment_home"))
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=office,
                is_active=False,
            ).exists()
        )
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=target_manager,
                area_office=office,
                is_active=True,
            ).exists()
        )

    def test_only_administrator_can_unassign_area_office(self):
        office = self.create_area_office("Protected Assignment Office", "FPBS", 1)
        assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
        )
        unassign_url = reverse(
            "dashboard:agm_area_office_assignment_unassign",
            args=(self.manager.pk, assignment.pk),
        )

        self.client.force_login(self.consumer)
        response = self.client.post(unassign_url)

        self.assertEqual(response.status_code, 403)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)

    def test_assignment_filters_combine_and_officer_search_shows_all_offices(self):
        first_office = self.create_area_office("Filter Office One", "FPBS", 1)
        second_office = self.create_area_office("Filter Office Two", "MPBS", 2)
        self.manager.first_name = "Nadia"
        self.manager.last_name = "Rahman"
        self.manager.save()
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=first_office,
            assigned_by=self.admin,
            is_active=True,
        )
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=second_office,
            assigned_by=self.admin,
            is_active=False,
        )

        active_filter_response = self.client.get(
            reverse("dashboard:assignment_home"),
            {
                "search": "Nadia Rahman",
                "employee_id": self.manager.employee_id,
                "area_office": first_office.pk,
                "status": "active",
            },
        )
        self.assertContains(active_filter_response, "Nadia Rahman")
        self.assertContains(active_filter_response, self.manager.employee_id)
        self.assertContains(active_filter_response, first_office.code)
        self.assertNotContains(active_filter_response, "network-manager")
        filtered_manager = list(active_filter_response.context["managers"])
        self.assertEqual(len(filtered_manager), 1)
        self.assertEqual(
            [
                assignment.area_office_id
                for assignment in filtered_manager[0].filtered_area_office_assignments
            ],
            [first_office.pk],
        )

        officer_filter_response = self.client.get(
            reverse("dashboard:assignment_home"),
            {"employee_id": self.manager.employee_id, "status": "all"},
        )
        self.assertContains(officer_filter_response, first_office.code)
        filtered_manager = list(officer_filter_response.context["managers"])[0]
        self.assertEqual(
            [
                assignment.area_office_id
                for assignment in filtered_manager.filtered_area_office_assignments
            ],
            [first_office.pk],
        )

    def test_assignment_area_office_filter_excludes_inactive_offices(self):
        active_office = self.create_area_office("Active Filter Office", "FPBS", 1)
        inactive_office = self.create_area_office("Inactive Filter Office", "MPBS", 2)
        inactive_office.is_active = False
        inactive_office.save(update_fields=("is_active", "updated_at"))

        response = self.client.get(reverse("dashboard:assignment_home"))
        allowed_office_ids = set(
            response.context["assignment_filters"]
            .fields["area_office"]
            .queryset.values_list("pk", flat=True)
        )

        self.assertIn(active_office.pk, allowed_office_ids)
        self.assertNotIn(inactive_office.pk, allowed_office_ids)

    def test_transfer_closes_previous_posting_and_creates_new_history(self):
        previous_office = self.create_area_office("Previous Posting", "FPBS", 1)
        next_office = AreaOffice.objects.create(
            headquarters=previous_office.headquarters,
            name="Next Posting",
        )
        previous_assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=previous_office,
            assigned_by=self.consumer,
            start_date=date(2020, 1, 15),
        )
        transfer_date = date(2024, 4, 27)
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )
        payload = {
            "headquarters": previous_office.headquarters_id,
            "area_offices": [next_office.pk],
            "effective_date": transfer_date.isoformat(),
            "transfer_reason": "Operational transfer",
            "remarks": "Coverage realignment",
        }

        warning_response = self.client.post(assignment_url, payload)
        self.assertTrue(warning_response.context["assignment_warnings"])
        response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(response, reverse("dashboard:assignment_home"))
        previous_assignment.refresh_from_db()
        next_assignment = AGMAreaOfficeAssignment.objects.get(
            user=self.manager,
            area_office=next_office,
            is_active=True,
        )
        self.assertFalse(previous_assignment.is_active)
        self.assertEqual(previous_assignment.end_date, transfer_date)
        self.assertEqual(previous_assignment.released_by, self.admin)
        self.assertEqual(previous_assignment.assigned_by, self.consumer)
        self.assertEqual(next_assignment.start_date, transfer_date)
        self.assertEqual(next_assignment.assigned_by, self.admin)
        self.assertEqual(next_assignment.transfer_reason, "Operational transfer")
        self.assertEqual(next_assignment.remarks, "Coverage realignment")
        self.assertEqual(
            AGMAreaOfficeAssignment.objects.filter(user=self.manager).count(),
            2,
        )

    def test_explicit_area_office_transfer_preserves_history_across_headquarters(self):
        source_office = self.create_area_office("Source Posting", "FPBS", 1)
        destination_office = self.create_area_office("Destination Posting", "MPBS", 2)
        source_assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=source_office,
            assigned_by=self.consumer,
            start_date=date(2020, 1, 15),
        )
        transfer_date = date(2024, 4, 27)
        transfer_url = reverse(
            "dashboard:agm_area_office_assignment_transfer",
            args=(self.manager.pk, source_assignment.pk),
        )

        get_response = self.client.get(transfer_url)
        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, source_office.name)
        self.assertContains(get_response, destination_office.code)

        response = self.client.post(
            transfer_url,
            {
                "new_area_office": destination_office.pk,
                "effective_date": transfer_date.isoformat(),
                "transfer_reason": "Operational transfer",
                "remarks": "Coverage realignment",
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('dashboard:agm_area_office_assignments', args=(self.manager.pk,))}"
            f"?headquarters={destination_office.headquarters_id}",
        )
        source_assignment.refresh_from_db()
        destination_assignment = AGMAreaOfficeAssignment.objects.get(
            user=self.manager,
            area_office=destination_office,
            is_active=True,
        )
        self.assertFalse(source_assignment.is_active)
        self.assertEqual(source_assignment.end_date, transfer_date)
        self.assertEqual(source_assignment.released_by, self.admin)
        self.assertEqual(source_assignment.transfer_reason, "Operational transfer")
        self.assertEqual(source_assignment.remarks, "Coverage realignment")
        self.assertEqual(source_assignment.assigned_by, self.consumer)
        self.assertEqual(destination_assignment.start_date, transfer_date)
        self.assertEqual(destination_assignment.assigned_by, self.admin)
        self.assertEqual(
            AGMAreaOfficeAssignment.objects.filter(user=self.manager).count(),
            2,
        )

    def test_area_office_transfer_conflict_requires_confirmation(self):
        source_office = self.create_area_office("Transfer Source", "FPBS", 1)
        destination_office = self.create_area_office("Shared Destination", "MPBS", 2)
        other_manager = User.objects.create_user(
            username="transfer-conflict-manager",
            password=TEST_PASSWORD,
            role=User.Role.ASSISTANT_GENERAL_MANAGER,
        )
        source_assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=source_office,
            assigned_by=self.admin,
        )
        other_assignment = AGMAreaOfficeAssignment.objects.create(
            user=other_manager,
            area_office=destination_office,
            assigned_by=self.admin,
        )
        transfer_url = reverse(
            "dashboard:agm_area_office_assignment_transfer",
            args=(self.manager.pk, source_assignment.pk),
        )
        payload = {
            "new_area_office": destination_office.pk,
            "effective_date": timezone.localdate().isoformat(),
            "transfer_reason": "Coverage change",
        }

        warning_response = self.client.post(transfer_url, payload)

        self.assertContains(warning_response, "Review assignment conflicts")
        self.assertContains(warning_response, destination_office.name)
        self.assertContains(warning_response, destination_office.code)
        self.assertContains(warning_response, other_manager.employee_id)
        self.assertContains(warning_response, "Confirm Transfer")
        source_assignment.refresh_from_db()
        self.assertTrue(source_assignment.is_active)
        self.assertFalse(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=destination_office,
                is_active=True,
            ).exists()
        )

        response = self.client.post(
            transfer_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('dashboard:agm_area_office_assignments', args=(self.manager.pk,))}"
            f"?headquarters={destination_office.headquarters_id}",
        )
        source_assignment.refresh_from_db()
        other_assignment.refresh_from_db()
        self.assertFalse(source_assignment.is_active)
        self.assertTrue(other_assignment.is_active)
        self.assertTrue(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=destination_office,
                is_active=True,
            ).exists()
        )

    def test_assignment_page_has_no_engineer_substation_assignment_actions(self):
        response = self.client.get(reverse("dashboard:assignment_home"))

        self.assertNotContains(response, "Engineer Substation assignments")
        self.assertNotContains(response, "Assign Substations")
        self.assertEqual(
            self.client.get(
                f"/organization/assignments/engineer/{self.engineer.pk}/"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/organization/assignments/engineer/{self.engineer.pk}/substations/1/transfer/"
            ).status_code,
            404,
        )

    def test_engineer_area_office_assignment_conflict_requires_confirmation(self):
        first_office = self.create_area_office("Engineer Office One", "FPBS", 1)
        second_office = self.create_area_office("Engineer Office Two", "MPBS", 2)
        assignment_url = reverse(
            "dashboard:engineer_area_office_assignments",
            args=(self.engineer.pk,),
        )
        payload = {
            "area_offices": [first_office.pk, second_office.pk],
            "effective_date": timezone.localdate().isoformat(),
            "transfer_reason": "Initial coverage",
            "remarks": "Two office responsibility",
        }

        warning_response = self.client.post(assignment_url, payload)

        self.assertEqual(warning_response.status_code, 200)
        self.assertContains(warning_response, "Review assignment conflicts")
        self.assertContains(warning_response, self.engineer.employee_id)
        self.assertContains(warning_response, first_office.name)
        self.assertContains(warning_response, first_office.code)
        self.assertContains(warning_response, second_office.name)
        self.assertContains(warning_response, second_office.code)
        self.assertContains(warning_response, "Confirm Assignment")
        self.assertFalse(
            EngineerAreaOfficeAssignment.objects.filter(
                user=self.engineer,
                area_office__isnull=False,
                is_active=True,
            ).exists()
        )

        response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(
            response,
            reverse("dashboard:assignment_home"),
        )
        assignments = list(
            EngineerAreaOfficeAssignment.objects.filter(
                user=self.engineer,
                area_office__in=(first_office, second_office),
                is_active=True,
            ).order_by("area_office__code")
        )
        self.assertEqual(len(assignments), 2)
        self.assertEqual(
            {assignment.assigned_by_id for assignment in assignments},
            {self.admin.pk},
        )
        self.assertEqual(
            {assignment.transfer_reason for assignment in assignments},
            {"Initial coverage"},
        )

    def test_engineer_area_office_shared_assignment_warns_and_allows_confirmation(self):
        office = self.create_area_office("Shared Engineer Office", "FPBS", 1)
        other_engineer = User.objects.create_user(
            username="shared-office-engineer",
            first_name="Nadia",
            last_name="Rahman",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICAL_ENGINEER,
        )
        self.engineer.first_name = "Rina"
        self.engineer.last_name = "Akter"
        self.engineer.save()
        other_assignment = EngineerAreaOfficeAssignment.objects.create(
            user=other_engineer,
            area_office=office,
            assigned_by=self.admin,
        )
        assignment_url = reverse(
            "dashboard:engineer_area_office_assignments",
            args=(self.engineer.pk,),
        )
        payload = {
            "area_offices": [office.pk],
            "effective_date": timezone.localdate().isoformat(),
        }

        warning_response = self.client.post(assignment_url, payload)

        self.assertContains(warning_response, "assigned to multiple officers")
        self.assertContains(warning_response, office.name)
        self.assertContains(warning_response, office.code)
        self.assertContains(warning_response, "Rina Akter")
        self.assertContains(warning_response, "Nadia Rahman")
        self.assertContains(warning_response, self.engineer.employee_id)
        self.assertContains(warning_response, other_engineer.employee_id)
        self.assertFalse(
            EngineerAreaOfficeAssignment.objects.filter(
                user=self.engineer,
                area_office=office,
                is_active=True,
            ).exists()
        )

        response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(response, reverse("dashboard:assignment_home"))
        other_assignment.refresh_from_db()
        self.assertTrue(other_assignment.is_active)
        self.assertEqual(
            EngineerAreaOfficeAssignment.objects.filter(
                area_office=office,
                is_active=True,
            ).count(),
            2,
        )

    def test_engineer_area_office_transfer_preserves_history_and_confirms_shared_office(self):
        source_office = self.create_area_office("Engineer Source Office", "FPBS", 1)
        destination_office = self.create_area_office(
            "Engineer Destination Office", "MPBS", 2
        )
        other_engineer = User.objects.create_user(
            username="engineer-transfer-conflict",
            password=TEST_PASSWORD,
            role=User.Role.ELECTRICAL_ENGINEER,
        )
        source_assignment = EngineerAreaOfficeAssignment.objects.create(
            user=self.engineer,
            area_office=source_office,
            assigned_by=self.consumer,
            start_date=date(2020, 1, 15),
        )
        other_assignment = EngineerAreaOfficeAssignment.objects.create(
            user=other_engineer,
            area_office=destination_office,
            assigned_by=self.admin,
        )
        transfer_url = reverse(
            "dashboard:engineer_area_office_assignment_transfer",
            args=(self.engineer.pk, source_assignment.pk),
        )
        transfer_date = date(2024, 4, 27)
        payload = {
            "new_area_office": destination_office.pk,
            "effective_date": transfer_date.isoformat(),
            "transfer_reason": "Service territory transfer",
            "remarks": "Preserve the outgoing posting",
        }

        warning_response = self.client.post(transfer_url, payload)
        self.assertContains(warning_response, "Review assignment conflicts")
        self.assertContains(warning_response, other_engineer.employee_id)
        source_assignment.refresh_from_db()
        self.assertTrue(source_assignment.is_active)

        response = self.client.post(
            transfer_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertRedirects(
            response,
            reverse(
                "dashboard:engineer_area_office_assignments",
                args=(self.engineer.pk,),
            ),
        )
        source_assignment.refresh_from_db()
        destination_assignment = EngineerAreaOfficeAssignment.objects.get(
            user=self.engineer,
            area_office=destination_office,
            is_active=True,
        )
        other_assignment.refresh_from_db()
        self.assertFalse(source_assignment.is_active)
        self.assertEqual(source_assignment.end_date, transfer_date)
        self.assertEqual(source_assignment.released_by, self.admin)
        self.assertEqual(source_assignment.transfer_reason, "Service territory transfer")
        self.assertEqual(source_assignment.remarks, "Preserve the outgoing posting")
        self.assertEqual(destination_assignment.start_date, transfer_date)
        self.assertEqual(destination_assignment.assigned_by, self.admin)
        self.assertTrue(other_assignment.is_active)

    def test_engineer_area_office_unassignment_records_release_and_is_admin_only(self):
        office = self.create_area_office("Engineer Release Office", "FPBS", 1)
        assignment = EngineerAreaOfficeAssignment.objects.create(
            user=self.engineer,
            area_office=office,
            assigned_by=self.admin,
            start_date=date(2020, 1, 15),
        )
        unassign_url = reverse(
            "dashboard:engineer_area_office_assignment_unassign",
            args=(self.engineer.pk, assignment.pk),
        )
        transfer_url = reverse(
            "dashboard:engineer_area_office_assignment_transfer",
            args=(self.engineer.pk, assignment.pk),
        )
        assign_url = reverse(
            "dashboard:engineer_area_office_assignments",
            args=(self.engineer.pk,),
        )

        self.client.force_login(self.consumer)
        self.assertEqual(self.client.get(assign_url).status_code, 403)
        self.assertEqual(self.client.get(transfer_url).status_code, 403)
        self.assertEqual(self.client.post(unassign_url).status_code, 403)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)

        self.client.force_login(self.admin)
        response = self.client.post(unassign_url)
        self.assertRedirects(
            response,
            reverse(
                "dashboard:engineer_area_office_assignments",
                args=(self.engineer.pk,),
            ),
        )
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)
        self.assertEqual(assignment.end_date, timezone.localdate())
        self.assertEqual(assignment.released_by, self.admin)
        self.assertTrue(
            EngineerAreaOfficeAssignment.objects.filter(pk=assignment.pk).exists()
        )

    def test_engineer_area_office_filters_and_posting_history(self):
        office_one = self.create_area_office("Engineer Filter Office One", "FPBS", 1)
        office_two = self.create_area_office("Engineer Filter Office Two", "MPBS", 2)
        self.engineer.first_name = "Rina"
        self.engineer.last_name = "Akter"
        self.engineer.email = "rina@example.com"
        self.engineer.save()
        current_assignment = EngineerAreaOfficeAssignment.objects.create(
            user=self.engineer,
            area_office=office_one,
            assigned_by=self.admin,
            start_date=date(2024, 1, 1),
        )
        previous_assignment = EngineerAreaOfficeAssignment.objects.create(
            user=self.engineer,
            area_office=office_two,
            assigned_by=self.consumer,
            released_by=self.admin,
            start_date=date(2020, 1, 1),
            end_date=date(2023, 1, 1),
            is_active=False,
        )

        filtered_response = self.client.get(
            reverse("dashboard:assignment_home"),
            {
                "engineer-search": "Rina Akter",
                "engineer-employee_id": self.engineer.employee_id,
                "engineer-area_office": office_one.pk,
                "engineer-status": "active",
            },
        )

        self.assertContains(filtered_response, "Electrical Engineer assignments")
        self.assertContains(filtered_response, "Rina Akter")
        self.assertContains(filtered_response, self.engineer.employee_id)
        self.assertContains(filtered_response, self.engineer.email)
        self.assertContains(filtered_response, office_one.name)
        self.assertContains(filtered_response, office_one.code)
        filtered_engineers = list(
            filtered_response.context["office_assignment_engineers"]
        )
        self.assertEqual([engineer.pk for engineer in filtered_engineers], [self.engineer.pk])
        self.assertEqual(
            [
                assignment.area_office_id
                for assignment in filtered_engineers[0].filtered_area_office_assignments
            ],
            [office_one.pk],
        )

        history_response = self.client.get(
            reverse("dashboard:employee_posting_history"),
            {
                "search": self.engineer.employee_id,
                "role": User.Role.ELECTRICAL_ENGINEER,
                "area_office": office_two.pk,
                "status": "inactive",
            },
        )
        self.assertContains(history_response, self.engineer.employee_id)
        self.assertContains(history_response, office_two.name)
        self.assertContains(history_response, office_two.code)
        self.assertEqual(
            history_response.context["records"][0]["assignment"].pk,
            previous_assignment.pk,
        )
        self.assertTrue(current_assignment.is_active)

    def test_active_engineer_area_office_assignment_grants_only_its_network_scope(self):
        office_one = self.create_area_office("Engineer Scoped Office", "FPBS", 1)
        office_two = self.create_area_office("Engineer Outside Office", "MPBS", 2)
        office_one_substation = Substation.objects.create(
            area_office=office_one,
            name="Office Scope Substation One",
        )
        office_one_substation_two = Substation.objects.create(
            area_office=office_one,
            name="Office Scope Substation Two",
        )
        outside_substation = Substation.objects.create(
            area_office=office_two,
            name="Outside Scope Substation",
        )
        feeder_one = Feeder.objects.create(
            substation=office_one_substation,
            name="Office Scope Feeder",
        )
        outside_feeder = Feeder.objects.create(
            substation=outside_substation,
            name="Outside Scope Feeder",
        )
        office_assignment = EngineerAreaOfficeAssignment.objects.create(
            user=self.engineer,
            area_office=office_one,
            assigned_by=self.admin,
        )

        self.client.force_login(self.engineer)
        substations = self.client.get(reverse("dashboard:substations"))
        self.assertContains(substations, office_one_substation.name)
        self.assertContains(substations, office_one_substation_two.name)
        self.assertNotContains(substations, outside_substation.name)
        feeders = self.client.get(reverse("dashboard:feeders"))
        self.assertContains(feeders, feeder_one.name)
        self.assertNotContains(feeders, outside_feeder.name)

        self.client.force_login(self.admin)
        self.client.post(
            reverse(
                "dashboard:engineer_area_office_assignment_unassign",
                args=(self.engineer.pk, office_assignment.pk),
            )
        )
        self.client.force_login(self.engineer)
        released_substations = self.client.get(reverse("dashboard:substations"))
        self.assertNotContains(released_substations, office_one_substation.name)
        self.assertNotContains(released_substations, office_one_substation_two.name)
        self.assertNotContains(
            self.client.get(reverse("dashboard:feeders")),
            feeder_one.name,
        )

    def test_transfer_with_effective_date_before_current_start_is_rejected(self):
        office = self.create_area_office("Current Posting", "FPBS", 1)
        next_office = AreaOffice.objects.create(
            headquarters=office.headquarters,
            name="Future Posting",
        )
        assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
            start_date=timezone.localdate(),
        )
        assignment_url = reverse(
            "dashboard:agm_area_office_assignments",
            args=(self.manager.pk,),
        )
        payload = {
            "headquarters": office.headquarters_id,
            "area_offices": [next_office.pk],
            "effective_date": (timezone.localdate() - timedelta(days=1)).isoformat(),
        }
        warning_response = self.client.post(assignment_url, payload)
        response = self.client.post(
            assignment_url,
            {
                **payload,
                "confirm_conflicts": "yes",
                "conflict_confirmation": warning_response.context[
                    "assignment_confirmation"
                ],
            },
        )

        self.assertContains(
            response,
            "effective date cannot precede an assignment&#x27;s start date",
        )
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)
        self.assertIsNone(assignment.end_date)
        self.assertFalse(
            AGMAreaOfficeAssignment.objects.filter(
                user=self.manager,
                area_office=next_office,
            ).exists()
        )

    def test_employee_posting_history_filters_and_employee_timeline(self):
        office = self.create_area_office("History Office", "FPBS", 1)
        previous_assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.consumer,
            released_by=self.admin,
            start_date=date(2020, 1, 15),
            end_date=date(2023, 4, 27),
            transfer_reason="Service territory change",
            remarks="Archived posting",
            is_active=False,
        )
        current_assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
            is_active=True,
        )
        substation = Substation.objects.create(
            area_office=office,
            name="History Substation",
        )
        EngineerAreaOfficeAssignment.objects.create(
            user=self.engineer,
            area_office=office,
            assigned_by=self.admin,
            start_date=date(2024, 1, 1),
        )
        history_url = reverse("dashboard:employee_posting_history")

        filtered_response = self.client.get(
            history_url,
            {
                "search": self.manager.employee_id,
                "role": User.Role.ASSISTANT_GENERAL_MANAGER,
                "area_office": office.pk,
                "status": "inactive",
                "date_from": "2020-01-01",
                "date_to": "2024-12-31",
                "sort": "recent",
            },
        )

        self.assertContains(filtered_response, self.manager.employee_id)
        self.assertContains(filtered_response, office.name)
        self.assertContains(filtered_response, office.code)
        self.assertContains(filtered_response, "3 years, 3 months, 12 days")
        self.assertContains(filtered_response, "Service territory change")
        self.assertContains(filtered_response, "Archived posting")
        self.assertContains(filtered_response, self.consumer.username)
        self.assertContains(filtered_response, self.admin.username)
        self.assertNotContains(filtered_response, substation.name)
        self.assertEqual(
            filtered_response.context["records"][0]["assignment"].pk,
            previous_assignment.pk,
        )

        timeline_response = self.client.get(
            reverse("dashboard:employee_posting_timeline", args=(self.manager.pk,)),
            {"sort": "chronological"},
        )
        timeline_records = timeline_response.context["records"]
        self.assertEqual(len(timeline_records), 2)
        self.assertEqual(timeline_records[0]["assignment"].pk, previous_assignment.pk)
        self.assertEqual(timeline_records[1]["assignment"].pk, current_assignment.pk)
        self.assertContains(timeline_response, "Unavailable")

        all_history_response = self.client.get(history_url)
        self.assertContains(all_history_response, self.engineer.employee_id)
        self.assertContains(all_history_response, office.name)
        self.assertContains(all_history_response, office.code)
        self.assertNotContains(all_history_response, substation.name)

    def test_promotion_keeps_existing_posting_assignment_unchanged(self):
        office = self.create_area_office("Promotion Posting Office", "FPBS", 1)
        assignment = AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office,
            assigned_by=self.admin,
            start_date=date(2024, 1, 1),
            remarks="Keep this posting",
            is_active=True,
        )
        original_assignment = {
            "user_id": assignment.user_id,
            "area_office_id": assignment.area_office_id,
            "assigned_by_id": assignment.assigned_by_id,
            "start_date": assignment.start_date,
            "end_date": assignment.end_date,
            "remarks": assignment.remarks,
            "is_active": assignment.is_active,
        }

        response = self.client.post(
            reverse("accounts:employee_promote", args=(self.manager.pk,)),
            {
                "designation": User.Role.DEPUTY_GENERAL_MANAGER,
                "effective_date": timezone.localdate().isoformat(),
                "remarks": "Promotion without a posting transfer",
            },
        )

        self.assertEqual(response.status_code, 302)
        assignment.refresh_from_db()
        self.assertEqual(
            {
                "user_id": assignment.user_id,
                "area_office_id": assignment.area_office_id,
                "assigned_by_id": assignment.assigned_by_id,
                "start_date": assignment.start_date,
                "end_date": assignment.end_date,
                "remarks": assignment.remarks,
                "is_active": assignment.is_active,
            },
            original_assignment,
        )
        self.manager.refresh_from_db()
        self.assertEqual(self.manager.role, User.Role.DEPUTY_GENERAL_MANAGER)
        self.assertEqual(
            AGMAreaOfficeAssignment.objects.filter(user=self.manager).count(),
            1,
        )
        self.assertContains(
            self.client.get(
                reverse("accounts:employee_promotion_history", args=(self.manager.pk,))
            ),
            "Promotion without a posting transfer",
        )
        self.assertContains(
            self.client.get(
                reverse("dashboard:employee_posting_timeline", args=(self.manager.pk,))
            ),
            "Keep this posting",
        )

    def test_posting_history_pages_require_system_administrator(self):
        self.client.force_login(self.consumer)

        history_response = self.client.get(
            reverse("dashboard:employee_posting_history")
        )
        timeline_response = self.client.get(
            reverse("dashboard:employee_posting_timeline",
                    args=(self.manager.pk,))
        )

        self.assertEqual(history_response.status_code, 403)
        self.assertEqual(timeline_response.status_code, 403)

    def test_manager_and_engineer_access_is_limited_to_assignments(self):
        office_one = self.create_area_office("Saltha", "FPBS", 1)
        office_two = self.create_area_office("Sreepur", "MPBS", 2)
        substation_one = Substation.objects.create(
            area_office=office_one,
            name="Saltha One",
        )
        substation_two = Substation.objects.create(
            area_office=office_one,
            name="Saltha Two",
        )
        outside_substation = Substation.objects.create(
            area_office=office_two,
            name="Sreepur One",
        )
        feeder_one = Feeder.objects.create(
            substation=substation_one,
            name="Saltha Feeder One",
        )
        feeder_two = Feeder.objects.create(
            substation=substation_two,
            name="Saltha Feeder Two",
        )
        outside_feeder = Feeder.objects.create(
            substation=outside_substation,
            name="Sreepur Feeder",
        )
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=office_one,
            assigned_by=self.admin,
        )

        self.client.force_login(self.manager)
        substation_list = self.client.get(reverse("dashboard:substations"))
        self.assertContains(substation_list, substation_one.name)
        self.assertContains(substation_list, substation_two.name)
        self.assertNotContains(substation_list, outside_substation.name)
        self.assertEqual(
            self.client.get(
                reverse("dashboard:substation_detail", args=(outside_substation.pk,))
            ).status_code,
            404,
        )
        forged_substation = self.client.post(
            reverse("dashboard:substation_create"),
            {
                "organization": office_two.headquarters.organization_id,
                "headquarters": office_two.headquarters_id,
                "area_office": office_two.pk,
                "name": "Forged Substation",
                "is_active": "on",
            },
        )
        self.assertEqual(forged_substation.status_code, 200)
        self.assertFalse(Substation.objects.filter(name="Forged Substation").exists())

        feeder_list = self.client.get(reverse("dashboard:feeders"))
        self.assertContains(feeder_list, feeder_one.name)
        self.assertContains(feeder_list, feeder_two.name)
        self.assertNotContains(feeder_list, outside_feeder.name)

        assignment_url = reverse(
            "dashboard:engineer_area_office_assignments",
            args=(self.engineer.pk,),
        )
        self.assertEqual(self.client.get(assignment_url).status_code, 403)

        inactive_office = self.create_area_office("Inactive Assignment Office", "FPBS", 2)
        inactive_office.is_active = False
        inactive_office.save(update_fields=("is_active", "updated_at"))
        self.client.force_login(self.admin)
        assignment_form = self.client.get(assignment_url)
        allowed_office_ids = set(
            assignment_form.context["form"]
            .fields["area_offices"]
            .queryset.values_list("pk", flat=True)
        )
        self.assertSetEqual(allowed_office_ids, {office_one.pk, office_two.pk})
        forged_assignment = self.client.post(
            assignment_url,
            {"area_offices": [office_one.pk, inactive_office.pk]},
        )
        self.assertEqual(forged_assignment.status_code, 200)
        self.assertFalse(
            EngineerAreaOfficeAssignment.objects.filter(user=self.engineer).exists()
        )
        valid_assignment = self.client.post(
            assignment_url,
            {"area_offices": [office_one.pk]},
        )
        self.assertRedirects(valid_assignment, reverse("dashboard:assignment_home"))
        self.assertEqual(
            EngineerAreaOfficeAssignment.objects.filter(
                user=self.engineer,
                is_active=True,
            ).count(),
            1,
        )

        self.client.force_login(self.engineer)
        engineer_substations = self.client.get(reverse("dashboard:substations"))
        self.assertContains(engineer_substations, substation_one.name)
        self.assertContains(engineer_substations, substation_two.name)
        self.assertNotContains(engineer_substations, outside_substation.name)
        engineer_feeders = self.client.get(reverse("dashboard:feeders"))
        self.assertContains(engineer_feeders, feeder_one.name)
        self.assertContains(engineer_feeders, feeder_two.name)
        self.assertNotContains(engineer_feeders, outside_feeder.name)
        self.assertEqual(
            self.client.get(
                reverse("dashboard:feeder_detail", args=(outside_feeder.pk,))
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("dashboard:substation_create"),
                {"area_office": office_one.pk, "name": "Engineer Created"},
            ).status_code,
            403,
        )
        dashboard = self.client.get(reverse("dashboard:engineer"))
        self.assertEqual(dashboard.context["hierarchy_counts"]["substations"], 2)
        self.assertEqual(dashboard.context["hierarchy_counts"]["feeders"], 2)

        self.client.force_login(self.manager)
        self.assertContains(
            self.client.get(reverse("dashboard:assignment_home")),
            office_one.name,
        )
        dashboard = self.client.get(reverse("dashboard:agm"))
        self.assertEqual(dashboard.context["hierarchy_counts"]["area_offices"], 1)
        self.assertEqual(dashboard.context["hierarchy_counts"]["substations"], 2)
        self.assertEqual(dashboard.context["hierarchy_counts"]["feeders"], 2)

        self.client.force_login(self.consumer)
        self.assertEqual(
            self.client.get(reverse("dashboard:assignment_home")).status_code,
            403,
        )

    def test_invalid_or_blank_id_query_params_do_not_crash_views(self):
        urls = [
            f"{reverse('dashboard:headquarters')}?organization=",
            f"{reverse('dashboard:headquarters')}?organization=invalid",
            f"{reverse('dashboard:area_office_list')}?organization=invalid",
            f"{reverse('dashboard:agm_area_office_assignments', args=(self.manager.pk,))}?headquarters=",
            f"{reverse('dashboard:agm_area_office_assignments', args=(self.manager.pk,))}?headquarters=invalid",
            f"{reverse('dashboard:agm_area_office_assignments', args=(self.manager.pk,))}?reactivate=invalid",
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)

    def test_agm_assignment_inactive_filter_displays_inactive_assignments(self):
        active_office = self.create_area_office("Active AGM Office", "FPBS", 1)
        inactive_office = self.create_area_office("Inactive AGM Office", "MPBS", 2)
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=active_office,
            assigned_by=self.admin,
            is_active=True,
        )
        AGMAreaOfficeAssignment.objects.create(
            user=self.manager,
            area_office=inactive_office,
            assigned_by=self.admin,
            is_active=False,
        )

        response = self.client.get(
            reverse("dashboard:assignment_home"),
            {"employee_id": self.manager.employee_id, "status": "inactive"},
        )
        self.assertEqual(response.status_code, 200)
        managers = list(response.context["managers"])
        self.assertEqual(len(managers), 1)
        self.assertEqual(
            [
                assignment.area_office_id
                for assignment in managers[0].filtered_area_office_assignments
            ],
            [inactive_office.pk],
        )

    def test_area_office_cannot_be_reparented_and_prefix_sequence_is_exact(self):
        org_one = PBSOrganization.objects.create(name="Alpha Power")
        hq_one = Headquarters.objects.create(organization=org_one, name="Alpha HQ")
        org_two = PBSOrganization.objects.create(name="Beta Power")
        hq_two = Headquarters.objects.create(organization=org_two, name="Beta HQ")

        office_ab = AreaOffice.objects.create(headquarters=hq_one, name="Alpha Beta")
        office_a = AreaOffice.objects.create(headquarters=hq_one, name="A")
        self.assertEqual(office_ab.code, "AP-AB00101")
        self.assertEqual(office_a.code, "AP-A00102")

        office_ab.headquarters = hq_two
        with self.assertRaises(ValidationError):
            office_ab.save()

    def test_paginated_list_templates_render_navigation_and_preserve_filters(self):
        for index in range(16):
            PBSOrganization.objects.create(name=f"Paginated PBS {index:02d}")

        org_response = self.client.get(reverse("dashboard:organization_list"))
        self.assertContains(org_response, "?page=2")

        org = PBSOrganization.objects.first()
        hq = Headquarters.objects.create(organization=org, name="Paginated HQ")
        for index in range(16):
            AreaOffice.objects.create(
                headquarters=hq,
                name=f"Paginated Office {index:02d}",
            )

        office_response = self.client.get(
            reverse("dashboard:area_office_list"),
            {"organization": str(org.pk)},
        )
        self.assertContains(office_response, f"&organization={org.pk}")

        sync_discovered_models()
        entry = DiscoveredDatabaseModel.objects.get(
            app_label="core",
            model_name="PBSOrganization",
        )
        entry.status = DiscoveredDatabaseModel.Status.APPROVED
        entry.save(update_fields=("status",))
        for index in range(16, 22):
            PBSOrganization.objects.create(name=f"Paginated PBS {index:02d}")

        db_response = self.client.get(
            reverse("dashboard:database_table_list", args=("core.PBSOrganization",)),
            {"status": "active"},
        )
        self.assertContains(db_response, "?page=2&status=active")


class HeadquartersAndAreaOfficeCodeGenerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="code-seq-admin",
            email="code-seq-admin@example.com",
            password=TEST_PASSWORD,
            role=User.Role.SYSTEM_ADMINISTRATOR,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_headquarters_numbering_increments_and_never_reuses_deleted_codes(self):
        org = PBSOrganization.objects.create(name="Bagerhat Palli Bidyut Samiti")
        hq1 = Headquarters.objects.create(organization=org, name="Bagerhat HQ One")
        self.assertEqual(hq1.code, "BPBS-HQ001")
        self.assertEqual(hq1.sequence, 1)

        hq1.delete()
        hq2 = Headquarters.objects.create(organization=org, name="Bagerhat HQ Two")
        self.assertEqual(hq2.code, "BPBS-HQ002")
        self.assertEqual(hq2.sequence, 2)

        hq2.delete()
        hq3 = Headquarters.objects.create(organization=org, name="Bagerhat HQ Three")
        self.assertEqual(hq3.code, "BPBS-HQ003")
        self.assertEqual(hq3.sequence, 3)

    def test_area_office_codes_embed_parent_hq_number_and_increment_per_hq(self):
        org = PBSOrganization.objects.create(name="Bagerhat Palli Bidyut Samiti")
        hq1 = Headquarters.objects.create(organization=org, name="Bagerhat HQ 1")
        mongla = AreaOffice.objects.create(headquarters=hq1, name="Mongla")
        rampal = AreaOffice.objects.create(headquarters=hq1, name="Rampal")
        morrelganj = AreaOffice.objects.create(headquarters=hq1, name="Morrelganj")

        self.assertEqual(mongla.code, "BPBS-MO00101")
        self.assertEqual(rampal.code, "BPBS-RA00102")
        self.assertEqual(morrelganj.code, "BPBS-MO00103")

        # Deleting an office never causes its sequence number to be reused.
        morrelganj.delete()
        fakirhat = AreaOffice.objects.create(headquarters=hq1, name="Fakirhat")
        self.assertEqual(fakirhat.code, "BPBS-FA00104")

    def test_area_office_numbering_is_independent_per_headquarters_and_uses_hq002(self):
        org_one = PBSOrganization.objects.create(name="Bagerhat Palli Bidyut Samiti")
        hq1 = Headquarters.objects.create(organization=org_one, name="HQ One")
        hq1.delete()
        hq2 = Headquarters.objects.create(organization=org_one, name="HQ Two")
        self.assertEqual(hq2.code, "BPBS-HQ002")

        first_under_hq2 = AreaOffice.objects.create(headquarters=hq2, name="Mongla")
        second_under_hq2 = AreaOffice.objects.create(headquarters=hq2, name="Mollahat")
        self.assertEqual(first_under_hq2.code, "BPBS-MO00201")
        self.assertEqual(second_under_hq2.code, "BPBS-MO00202")

        org_two = PBSOrganization.objects.create(name="Khulna Palli Bidyut Samiti")
        other_hq = Headquarters.objects.create(organization=org_two, name="Khulna HQ")
        self.assertEqual(other_hq.code, "KPBS-HQ001")
        first_under_other = AreaOffice.objects.create(
            headquarters=other_hq,
            name="Dumuria",
        )
        self.assertEqual(first_under_other.code, "KPBS-DU00101")

    def test_duplicate_sequence_and_code_constraints_are_enforced(self):
        org = PBSOrganization.objects.create(name="Jessore Palli Bidyut Samiti")
        hq = Headquarters.objects.create(organization=org, name="Jessore HQ")
        office = AreaOffice.objects.create(headquarters=hq, name="Abhaynagar")

        with self.assertRaises(IntegrityError):
            AreaOffice.objects.bulk_create(
                [
                    AreaOffice(
                        headquarters=hq,
                        name="Duplicate Seq Office",
                        code="JPBS-DS00199",
                        sequence=office.sequence,
                    )
                ]
            )

    def test_headquarters_maximum_sequence_validation(self):
        org = PBSOrganization.objects.create(name="Limit Test PBS")
        PBSOrganization.objects.filter(pk=org.pk).update(
            headquarters_sequence=Headquarters.MAX_SEQUENCE
        )
        org.refresh_from_db()

        with self.assertRaises(ValidationError):
            Headquarters.objects.create(organization=org, name="Overflow HQ")

        response = self.client.post(
            reverse("dashboard:headquarters"),
            {
                "organization": org.pk,
                "name": "Overflow HQ Form",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Maximum Headquarters sequence limit (999)")
        self.assertFalse(Headquarters.objects.filter(organization=org).exists())

    def test_area_office_maximum_sequence_validation(self):
        org = PBSOrganization.objects.create(name="Office Limit PBS")
        hq = Headquarters.objects.create(organization=org, name="Office Limit HQ")
        Headquarters.objects.filter(pk=hq.pk).update(
            area_office_sequence=AreaOffice.MAX_SEQUENCE
        )
        hq.refresh_from_db()

        with self.assertRaises(ValidationError):
            AreaOffice.objects.create(headquarters=hq, name="Overflow Office")

        response = self.client.post(
            reverse("dashboard:area_office_create"),
            {
                "headquarters": hq.pk,
                "name": "Overflow Office Form",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Maximum Area Office sequence limit (99)")
        self.assertFalse(AreaOffice.objects.filter(headquarters=hq).exists())


class HeadquartersAreaOfficeCodeMigrationTests(TransactionTestCase):
    def test_migration_0010_updates_existing_codes_and_preserves_relationships(self):
        executor = MigrationExecutor(connection)
        try:
            old_apps = executor.migrate(
                [
                    ("core", "0009_engineer_area_office_postings"),
                    ("accounts", "0007_remove_agm_dgm_role"),
                ]
            ).apps
            OldOrg = old_apps.get_model("core", "PBSOrganization")
            OldHQ = old_apps.get_model("core", "Headquarters")
            OldOffice = old_apps.get_model("core", "AreaOffice")
            OldSubstation = old_apps.get_model("core", "Substation")
            OldFeeder = old_apps.get_model("core", "Feeder")
            OldAGMAssignment = old_apps.get_model("core", "AGMAreaOfficeAssignment")
            OldUser = old_apps.get_model("accounts", "User")

            org = OldOrg.objects.create(
                name="Migration Test Palli Bidyut Samiti",
                code="MTPBS",
                sequence=99,
            )
            hq = OldHQ.objects.create(
                organization=org,
                name="Migration Test HQ",
                code="MTPBS-HQ",
            )
            office_one = OldOffice.objects.create(
                headquarters=hq,
                name="Migration Sadar",
                code="MTPBS-MS001",
                sequence=1,
                is_active=True,
            )
            office_two = OldOffice.objects.create(
                headquarters=hq,
                name="Saltha Mig",
                code="MTPBS-SP001",
                sequence=1,
                is_active=False,
            )
            substation = OldSubstation.objects.create(
                area_office=office_two,
                name="Saltha Mig SS",
                code="MTPBS-SP001-SS01",
                sequence=1,
            )
            feeder = OldFeeder.objects.create(
                substation=substation,
                name="F01",
                code="MTPBS-SP001-SS01-F01",
                sequence=1,
            )
            manager = OldUser.objects.create(
                username="mig-agm",
                role="assistant_general_manager",
                employee_number=101,
                employee_id="AD00101",
            )
            assignment = OldAGMAssignment.objects.create(
                user=manager,
                area_office=office_one,
                is_active=True,
            )

            executor.loader.build_graph()
            new_apps = executor.migrate(
                [("core", "0011_sync_substation_feeder_codes")]
            ).apps
            NewOrg = new_apps.get_model("core", "PBSOrganization")
            NewHQ = new_apps.get_model("core", "Headquarters")
            NewOffice = new_apps.get_model("core", "AreaOffice")
            NewSubstation = new_apps.get_model("core", "Substation")
            NewFeeder = new_apps.get_model("core", "Feeder")
            NewAGMAssignment = new_apps.get_model("core", "AGMAreaOfficeAssignment")

            migrated_org = NewOrg.objects.get(pk=org.pk)
            migrated_hq = NewHQ.objects.get(pk=hq.pk)
            migrated_o1 = NewOffice.objects.get(pk=office_one.pk)
            migrated_o2 = NewOffice.objects.get(pk=office_two.pk)
            migrated_ss = NewSubstation.objects.get(pk=substation.pk)
            migrated_fd = NewFeeder.objects.get(pk=feeder.pk)

            self.assertEqual(migrated_org.headquarters_sequence, 1)
            self.assertEqual(migrated_hq.code, "MTPBS-HQ001")
            self.assertEqual(migrated_hq.sequence, 1)
            self.assertEqual(migrated_hq.area_office_sequence, 2)

            self.assertEqual(migrated_o1.code, "MTPBS-MS00101")
            self.assertEqual(migrated_o1.sequence, 1)
            self.assertTrue(migrated_o1.is_active)

            # Preserves legacy prefix MTPBS-SP even though name is "Saltha Mig".
            self.assertEqual(migrated_o2.code, "MTPBS-SP00102")
            self.assertEqual(migrated_o2.sequence, 2)
            self.assertFalse(migrated_o2.is_active)

            self.assertEqual(migrated_ss.area_office_id, office_two.pk)
            self.assertEqual(migrated_ss.code, "MTPBS-SP00102-SS01")
            self.assertEqual(migrated_fd.substation_id, substation.pk)
            self.assertEqual(migrated_fd.code, "MTPBS-SP00102-SS01-F01")
            self.assertEqual(
                NewAGMAssignment.objects.get(pk=assignment.pk).area_office_id,
                office_one.pk,
            )
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
