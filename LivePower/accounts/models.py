from decimal import Decimal
import time

from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.core.exceptions import ValidationError
from django.db import OperationalError, connections, models, transaction
from django.db.models import F
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone


MIN_ELECTRICAL_LOAD_KW = Decimal("0.01")
MAX_ELECTRICAL_LOAD_KW = Decimal("5000.00")


def validate_mobile_number(value):
    if not value.strip():
        return
    digit_count = sum(character.isdigit() for character in value)
    if not 7 <= digit_count <= 15:
        raise ValidationError("Enter a mobile number containing 7 to 15 digits.")


def validate_electrical_load_kw(value):
    if value is None:
        return
    if value <= Decimal("0"):
        raise ValidationError("Electrical load must be greater than 0 kW.")
    if value > MAX_ELECTRICAL_LOAD_KW:
        raise ValidationError(
            f"Electrical load cannot exceed {MAX_ELECTRICAL_LOAD_KW:,.2f} kW."
        )


class ConsumerCategory(models.TextChoices):
    RESIDENTIAL = "residential", "Residential"
    COMMERCIAL = "commercial", "Commercial"
    INDUSTRIAL = "industrial", "Industrial"
    AGRICULTURAL = "agricultural", "Agricultural"
    INSTITUTIONAL = "institutional", "Institutional"
    OTHER = "other", "Other"


class ConnectionType(models.TextChoices):
    SINGLE_PHASE = "single_phase", "Single-phase"
    THREE_PHASE = "three_phase", "Three-phase"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", self.model.Role.SYSTEM_ADMINISTRATOR)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        SYSTEM_ADMINISTRATOR = "system_administrator", "System Administrator"
        DESIGNATION_REVIEW_REQUIRED = (
            "designation_review_required",
            "Designation review required",
        )
        ASSISTANT_GENERAL_MANAGER = "assistant_general_manager", "AGM"
        DEPUTY_GENERAL_MANAGER = "deputy_general_manager", "DGM"
        GENERAL_MANAGER = "general_manager", "GM"
        ELECTRICAL_ENGINEER = "electrical_engineer", "Electrical Engineer"
        FIELD_TECHNICIAN = "field_technician", "Line Man / Field Technician"
        CUSTOMER_SUPPORT_OFFICER = "customer_support_officer", "Customer Support Officer"
        ELECTRICITY_CONSUMER = "electricity_consumer", "Electricity Consumer / Customer"
        MONITORING_TEAM = "monitoring_team", "Monitoring Team"

    role = models.CharField(
        max_length=32,
        choices=Role.choices,
        default=Role.ELECTRICITY_CONSUMER,
    )
    mobile_number = models.CharField(
        max_length=32,
        blank=True,
        validators=(validate_mobile_number,),
    )
    address = models.TextField(blank=True)
    employee_number = models.PositiveIntegerField(editable=False)
    employee_id = models.CharField(
        max_length=16,
        unique=True,
        editable=False,
    )

    objects = UserManager()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("employee_number",),
                condition=Q(
                    role__in=(
                        "designation_review_required",
                        "assistant_general_manager",
                        "deputy_general_manager",
                        "general_manager",
                        "electrical_engineer",
                        "field_technician",
                        "customer_support_officer",
                        "monitoring_team",
                    )
                ),
                name="uniq_emp_number_employee",
            ),
            models.UniqueConstraint(
                fields=("employee_number",),
                condition=Q(role="electricity_consumer"),
                name="uniq_emp_number_consumer",
            ),
            models.UniqueConstraint(
                fields=("employee_number",),
                condition=Q(role="system_administrator"),
                name="uniq_emp_number_admin",
            ),
        )

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or self._state.db or "default"
        if self._state.adding:
            if self.employee_id or self.employee_number:
                raise ValidationError("Employee/User IDs are generated automatically.")
            original_pk = self.pk
            for attempt in range(10):
                try:
                    with transaction.atomic(using=using):
                        self.employee_number = allocate_employee_number(
                            self.role,
                            using=using,
                        )
                        self.employee_id = format_employee_id(
                            self.role,
                            self.employee_number,
                        )
                        super().save(*args, **kwargs)
                        if self.role in PROFILE_EMPLOYEE_ROLES:
                            sync_employee_profile(self, using=using)
                    return
                except OperationalError as error:
                    is_sqlite_lock = (
                        connections[using].vendor == "sqlite"
                        and "locked" in str(error).lower()
                    )
                    if not is_sqlite_lock or attempt == 9:
                        raise
                    self.pk = original_pk
                    self._state.adding = True
                    self._state.db = None
                    self.employee_id = ""
                    self.employee_number = None
                    time.sleep(min(0.01 * (2**attempt), 0.25))
            return

        stored_user = (
            type(self).objects.using(using)
            .values("employee_id", "employee_number", "role")
            .get(pk=self.pk)
        )
        if self.role != stored_user["role"]:
            raise ValidationError(
                "Employee designations can only be changed through the promotion workflow."
            )
        if (
            self.employee_id != stored_user["employee_id"]
            or self.employee_number != stored_user["employee_number"]
        ):
            raise ValidationError("Employee/User IDs cannot be changed.")
        super().save(*args, **kwargs)
        if self.role in PROFILE_EMPLOYEE_ROLES:
            sync_employee_profile(self, using=using)

    def __str__(self):
        return self.username


ROLE_EMPLOYEE_ID_PREFIXES = {
    User.Role.SYSTEM_ADMINISTRATOR: "SA",
    User.Role.ASSISTANT_GENERAL_MANAGER: "AD",
    User.Role.DEPUTY_GENERAL_MANAGER: "DG",
    User.Role.GENERAL_MANAGER: "GM",
    User.Role.ELECTRICAL_ENGINEER: "EE",
    User.Role.FIELD_TECHNICIAN: "LM",
    User.Role.CUSTOMER_SUPPORT_OFFICER: "CS",
    User.Role.ELECTRICITY_CONSUMER: "EC",
    User.Role.MONITORING_TEAM: "MT",
}

MANAGEMENT_ROLES = (
    User.Role.ASSISTANT_GENERAL_MANAGER,
    User.Role.DEPUTY_GENERAL_MANAGER,
    User.Role.GENERAL_MANAGER,
)

EMPLOYEE_DESIGNATION_ROLES = (
    User.Role.ASSISTANT_GENERAL_MANAGER,
    User.Role.DEPUTY_GENERAL_MANAGER,
    User.Role.GENERAL_MANAGER,
    User.Role.ELECTRICAL_ENGINEER,
    User.Role.FIELD_TECHNICIAN,
    User.Role.CUSTOMER_SUPPORT_OFFICER,
    User.Role.MONITORING_TEAM,
)

EMPLOYEE_DESIGNATION_CHOICES = tuple(
    (role, User.Role(role).label) for role in EMPLOYEE_DESIGNATION_ROLES
)


class EmployeeIdSequence(models.Model):
    role = models.CharField(max_length=32, unique=True)
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("role",)


def employee_id_scope(role):
    if role == User.Role.ELECTRICITY_CONSUMER:
        return "consumer"
    if role == User.Role.SYSTEM_ADMINISTRATOR:
        return "administrator"
    if role in EMPLOYEE_DESIGNATION_ROLES or role in MANAGEMENT_ROLES:
        return "employee"
    raise ValidationError({"role": "Select a valid role to generate an Employee/User ID."})


def allocate_employee_number(role, *, using="default"):
    prefix = ROLE_EMPLOYEE_ID_PREFIXES.get(role)
    if prefix is None:
        raise ValidationError({"role": "Select a valid role to generate an Employee/User ID."})

    scope = employee_id_scope(role)
    updated = EmployeeIdSequence.objects.using(using).filter(
        role=scope,
        last_value__lt=99999,
    ).update(
        last_value=F("last_value") + 1
    )
    if updated != 1:
        if EmployeeIdSequence.objects.using(using).filter(role=scope).exists():
            raise ValidationError("The Employee/User ID sequence has reached its limit.")
        raise RuntimeError(f"No Employee/User ID sequence is configured for {scope!r}.")

    return EmployeeIdSequence.objects.using(using).values_list(
        "last_value",
        flat=True,
    ).get(role=scope)


def format_employee_id(role, employee_number):
    prefix = ROLE_EMPLOYEE_ID_PREFIXES.get(role)
    if prefix is None:
        raise ValidationError({"role": "Select a valid role to generate an Employee/User ID."})
    return f"{prefix}{employee_number:05d}"


def change_employee_designation(user_id, new_role, *, using="default"):
    if new_role not in EMPLOYEE_DESIGNATION_ROLES:
        raise ValidationError({"role": "Select a valid employee designation."})
    with transaction.atomic(using=using):
        user = User.objects.using(using).select_for_update().get(pk=user_id)
        if user.role in (
            User.Role.SYSTEM_ADMINISTRATOR,
            User.Role.ELECTRICITY_CONSUMER,
        ):
            raise ValidationError("Only employee accounts can be promoted.")
        if user.role == new_role:
            raise ValidationError({"role": "Select a different designation."})
        new_employee_id = format_employee_id(new_role, user.employee_number)
        User.objects.using(using).filter(pk=user.pk).update(
            role=new_role,
            employee_id=new_employee_id,
        )
        EmployeeProfile.objects.using(using).filter(user_id=user.pk).update(
            designation=new_role,
            employee_id=new_employee_id,
        )
        user.role = new_role
        user.employee_id = new_employee_id
        return user


class LegacyEmployeeIdentifier(models.Model):
    user = models.ForeignKey(
        User,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="legacy_employee_identifiers",
    )
    previous_employee_id = models.CharField(max_length=16, unique=True)
    current_employee_id = models.CharField(max_length=16)
    migrated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("user_id",)


class LegacyEmployeeIdSequence(models.Model):
    role = models.CharField(max_length=32, unique=True)
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("role",)


class PromotionHistory(models.Model):
    employee = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="promotion_history",
    )
    previous_designation = models.CharField(max_length=64, blank=True)
    new_designation = models.CharField(max_length=32, choices=EMPLOYEE_DESIGNATION_CHOICES)
    previous_employee_id = models.CharField(max_length=16, blank=True)
    new_employee_id = models.CharField(max_length=16)
    effective_date = models.DateField()
    recorded_at = models.DateTimeField(auto_now_add=True)
    recorded_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="recorded_promotions",
    )
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ("effective_date", "recorded_at", "pk")
        indexes = (
            models.Index(fields=("employee", "effective_date")),
            models.Index(fields=("new_designation", "effective_date")),
        )

    def __str__(self):
        return f"{self.employee} - {self.get_new_designation_display()} ({self.effective_date})"


PUBLIC_REGISTRATION_ROLES = tuple(
    (value, label)
    for value, label in User.Role.choices
    if value != User.Role.SYSTEM_ADMINISTRATOR
)

# Roles a System Administrator may assign when creating an employee account.
EMPLOYEE_ROLES = (
    User.Role.ASSISTANT_GENERAL_MANAGER,
    User.Role.DEPUTY_GENERAL_MANAGER,
    User.Role.GENERAL_MANAGER,
    User.Role.ELECTRICAL_ENGINEER,
    User.Role.FIELD_TECHNICIAN,
    User.Role.CUSTOMER_SUPPORT_OFFICER,
    User.Role.MONITORING_TEAM,
)
EMPLOYEE_ROLE_CHOICES = tuple(
    (value, label) for value, label in User.Role.choices if value in EMPLOYEE_ROLES
)

# Public self-registration is limited to Electricity Consumers. The model field
# keeps its historical choices so legacy employee requests remain readable
# without a schema migration.
CONSUMER_REGISTRATION_ROLES = (
    (User.Role.ELECTRICITY_CONSUMER, User.Role.ELECTRICITY_CONSUMER.label),
)


class RegistrationRequest(models.Model):
    ConsumerCategory = ConsumerCategory
    ConnectionType = ConnectionType

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    full_name = models.CharField(max_length=255)
    username = models.CharField(max_length=150)
    email = models.EmailField(max_length=254)
    phone_number = models.CharField(max_length=32)
    requested_role = models.CharField(max_length=32, choices=PUBLIC_REGISTRATION_ROLES)
    consumer_category = models.CharField(
        max_length=24,
        choices=ConsumerCategory.choices,
        blank=True,
        default="",
        db_index=True,
    )
    requested_load_kw = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        blank=True,
        null=True,
        validators=(validate_electrical_load_kw,),
    )
    connection_type = models.CharField(
        max_length=24,
        choices=ConnectionType.choices,
        blank=True,
        default="",
    )
    headquarters = models.ForeignKey(
        "core.Headquarters",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="consumer_registration_requests",
    )
    area_office = models.ForeignKey(
        "core.AreaOffice",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="consumer_registration_requests",
    )
    address = models.TextField(blank=True)
    village_locality = models.CharField(max_length=255, blank=True)
    post_office = models.CharField(max_length=255, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    application_remarks = models.TextField(blank=True, default="")
    reason = models.TextField(blank=True)
    password_digest = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(blank=True, null=True)
    reviewed_by = models.ForeignKey(
        User,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_registration_requests",
    )

    class Meta:
        ordering = ("-created_at",)
        permissions = (
            ("review_registration_request", "Can review registration requests"),
        )
        constraints = (
            models.UniqueConstraint(
                Lower("username"),
                condition=Q(status="pending"),
                name="pending_registration_username_ci_unique",
            ),
            models.UniqueConstraint(
                Lower("email"),
                condition=Q(status="pending"),
                name="pending_registration_email_ci_unique",
            ),
            models.CheckConstraint(
                condition=(
                    Q(requested_load_kw__isnull=True)
                    | Q(
                        requested_load_kw__gt=Decimal("0"),
                        requested_load_kw__lte=MAX_ELECTRICAL_LOAD_KW,
                    )
                ),
                name="reg_req_requested_load_kw_range",
            ),
        )

    def __str__(self):
        return f"{self.username} - {self.get_status_display()}"

    @property
    def is_consumer_request(self):
        return self.requested_role == User.Role.ELECTRICITY_CONSUMER


PROFILE_EMPLOYEE_ROLES = (
    *EMPLOYEE_DESIGNATION_ROLES,
    User.Role.DESIGNATION_REVIEW_REQUIRED,
)


class EmployeeProfile(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.PROTECT,
        related_name="employee_profile",
    )
    employee_number = models.PositiveIntegerField(unique=True, editable=False)
    employee_id = models.CharField(max_length=16, unique=True, editable=False)
    designation = models.CharField(
        max_length=32,
        choices=User.Role.choices,
    )
    mobile_number = models.CharField(
        max_length=32,
        blank=True,
        validators=(validate_mobile_number,),
    )
    address = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("employee_id",)

    def clean(self):
        super().clean()
        if self.user_id:
            if self.user.role not in PROFILE_EMPLOYEE_ROLES:
                raise ValidationError(
                    {"user": "Only employee accounts can have an EmployeeProfile."}
                )
            if ConsumerProfile.objects.filter(user_id=self.user_id).exists():
                raise ValidationError(
                    "An account cannot have both an EmployeeProfile and a ConsumerProfile."
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.employee_id})"


def sync_employee_profile(user, *, using="default"):
    if not user.pk or user.role not in PROFILE_EMPLOYEE_ROLES:
        return None
    profile, _ = EmployeeProfile.objects.using(using).update_or_create(
        user=user,
        defaults={
            "employee_number": user.employee_number,
            "employee_id": user.employee_id,
            "designation": user.role,
            "mobile_number": user.mobile_number,
            "address": user.address,
        },
    )
    return profile


class ConsumerNumberSequence(models.Model):
    MAX_SEQUENCE = 9_999_999

    key = models.CharField(max_length=32, unique=True, default="global")
    last_value = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ("key",)


def allocate_consumer_sequence(*, using="default"):
    ConsumerNumberSequence.objects.using(using).get_or_create(
        key="global",
        defaults={"last_value": 0},
    )
    updated = (
        ConsumerNumberSequence.objects.using(using)
        .filter(key="global", last_value__lt=ConsumerNumberSequence.MAX_SEQUENCE)
        .update(last_value=F("last_value") + 1)
    )
    if updated != 1:
        raise ValidationError(
            f"Maximum global consumer sequence limit "
            f"({ConsumerNumberSequence.MAX_SEQUENCE}) has been reached."
        )
    return (
        ConsumerNumberSequence.objects.using(using)
        .values_list("last_value", flat=True)
        .get(key="global")
    )


def format_consumer_number(area_office, feeder, sequence):
    feeder_code = f"F{feeder.sequence:02d}"
    return f"{area_office.code}-{feeder_code}-{sequence:07d}"


def validate_consumer_feeder_assignment(area_office, feeder):
    if area_office is None:
        raise ValidationError("Select an Area Office before assigning a Feeder.")
    if not (
        area_office.is_active
        and area_office.headquarters.is_active
        and area_office.headquarters.organization.is_active
    ):
        raise ValidationError(
            "Cannot assign a Feeder under an inactive Area Office, Headquarters, or PBS Organization."
        )
    if feeder is None:
        raise ValidationError("Select a Feeder belonging to the consumer's Area Office.")
    if not feeder.is_active or not feeder.substation.is_active:
        raise ValidationError("Select an active Feeder under an active Substation.")
    if feeder.substation.area_office_id != area_office.pk:
        raise ValidationError(
            "Selected Feeder does not belong to the consumer's Area Office."
        )


class ConsumerProfile(models.Model):
    ConsumerCategory = ConsumerCategory
    ConnectionType = ConnectionType

    class ApplicationStatus(models.TextChoices):
        PENDING = "pending", "Pending Approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        MIGRATION_REVIEW = "migration_review", "Migration Review"

    user = models.OneToOneField(
        User,
        on_delete=models.PROTECT,
        related_name="consumer_profile",
    )
    consumer_sequence = models.PositiveBigIntegerField(
        blank=True,
        null=True,
        unique=True,
        editable=False,
    )
    consumer_number = models.CharField(
        max_length=40,
        blank=True,
        null=True,
        unique=True,
        editable=False,
    )
    consumer_category = models.CharField(
        max_length=24,
        choices=ConsumerCategory.choices,
        blank=True,
        default="",
        db_index=True,
    )
    requested_load_kw = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        blank=True,
        null=True,
        validators=(validate_electrical_load_kw,),
    )
    sanctioned_load_kw = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        blank=True,
        null=True,
        validators=(validate_electrical_load_kw,),
    )
    connection_type = models.CharField(
        max_length=24,
        choices=ConnectionType.choices,
        blank=True,
        default="",
    )
    application_remarks = models.TextField(blank=True, default="")
    headquarters = models.ForeignKey(
        "core.Headquarters",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="consumers",
    )
    area_office = models.ForeignKey(
        "core.AreaOffice",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="consumers",
    )
    feeder = models.ForeignKey(
        "core.Feeder",
        blank=True,
        null=True,
        on_delete=models.PROTECT,
        related_name="consumers",
    )
    device_identifier = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        unique=True,
        help_text="Compact ESP32 / MQTT device identifier mapped to this consumer.",
    )
    mobile_number = models.CharField(
        max_length=32,
        blank=True,
        validators=(validate_mobile_number,),
    )
    full_address = models.TextField(blank=True)
    village_locality = models.CharField(max_length=255, blank=True)
    post_office = models.CharField(max_length=255, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    application_status = models.CharField(
        max_length=24,
        choices=ApplicationStatus.choices,
        default=ApplicationStatus.PENDING,
        db_index=True,
    )
    reviewed_by = models.ForeignKey(
        User,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_consumers",
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "pk")
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(requested_load_kw__isnull=True)
                    | Q(
                        requested_load_kw__gt=Decimal("0"),
                        requested_load_kw__lte=MAX_ELECTRICAL_LOAD_KW,
                    )
                ),
                name="consumer_requested_load_kw_range",
            ),
            models.CheckConstraint(
                condition=(
                    Q(sanctioned_load_kw__isnull=True)
                    | Q(
                        sanctioned_load_kw__gt=Decimal("0"),
                        sanctioned_load_kw__lte=MAX_ELECTRICAL_LOAD_KW,
                    )
                ),
                name="consumer_sanctioned_load_kw_range",
            ),
        )

    def clean(self):
        super().clean()
        if self.user_id:
            if self.user.role != User.Role.ELECTRICITY_CONSUMER:
                raise ValidationError(
                    {"user": "Only Electricity Consumer accounts can have a ConsumerProfile."}
                )
            if EmployeeProfile.objects.filter(user_id=self.user_id).exists():
                raise ValidationError(
                    "An account cannot have both a ConsumerProfile and an EmployeeProfile."
                )
        if self.headquarters_id and self.area_office_id:
            if self.area_office.headquarters_id != self.headquarters_id:
                raise ValidationError(
                    {"area_office": "Area Office must belong to the selected Headquarters."}
                )
        if self.feeder_id and self.area_office_id:
            if self.feeder.substation.area_office_id != self.area_office_id:
                raise ValidationError(
                    {"feeder": "Feeder must belong to the selected Area Office."}
                )

    def save(self, *args, **kwargs):
        if self.device_identifier is not None:
            stripped = self.device_identifier.strip()
            self.device_identifier = stripped or None
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def is_approved(self):
        return (
            self.application_status == self.ApplicationStatus.APPROVED
            and bool(self.consumer_number)
            and self.feeder_id is not None
        )

    def __str__(self):
        label = self.consumer_number or "Pending consumer number"
        return f"{self.user.get_full_name() or self.user.username} ({label})"


class ConsumerAssignmentHistory(models.Model):
    consumer = models.ForeignKey(
        ConsumerProfile,
        on_delete=models.PROTECT,
        related_name="assignment_history",
    )
    area_office = models.ForeignKey(
        "core.AreaOffice",
        on_delete=models.PROTECT,
        related_name="consumer_assignment_history",
    )
    feeder = models.ForeignKey(
        "core.Feeder",
        on_delete=models.PROTECT,
        related_name="consumer_assignment_history",
    )
    assigned_by = models.ForeignKey(
        User,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="assigned_consumer_feeders",
    )
    assigned_at = models.DateTimeField(default=timezone.now)
    released_at = models.DateTimeField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ("-assigned_at", "-pk")
        constraints = (
            models.UniqueConstraint(
                fields=("consumer",),
                condition=Q(is_active=True),
                name="uniq_active_consumer_feeder_assignment",
            ),
        )

    def __str__(self):
        return f"{self.consumer} -> {self.feeder.code}"


def assign_consumer_feeder(
    consumer_profile,
    area_office,
    feeder,
    *,
    actor=None,
    remarks="",
    using="default",
):
    """Assign or reassign a consumer's Area Office and Feeder atomically.

    Generates the permanent global 7-digit ``consumer_number`` only on first-time
    feeder assignment; subsequent office/feeder changes preserve the original
    ``consumer_number`` and ``consumer_sequence``.
    """
    validate_consumer_feeder_assignment(area_office, feeder)
    for attempt in range(10):
        try:
            with transaction.atomic(using=using):
                profile = (
                    ConsumerProfile.objects.using(using)
                    .select_for_update()
                    .get(pk=consumer_profile.pk)
                )
                now = timezone.now()
                if not profile.consumer_number:
                    seq = allocate_consumer_sequence(using=using)
                    profile.consumer_sequence = seq
                    profile.consumer_number = format_consumer_number(area_office, feeder, seq)

                ConsumerAssignmentHistory.objects.using(using).filter(
                    consumer=profile,
                    is_active=True,
                ).update(is_active=False, released_at=now)

                profile.headquarters = area_office.headquarters
                profile.area_office = area_office
                profile.feeder = feeder
                profile.application_status = ConsumerProfile.ApplicationStatus.APPROVED
                if actor is not None and not profile.reviewed_by_id:
                    profile.reviewed_by = actor
                    profile.reviewed_at = now
                profile.save(using=using)

                ConsumerAssignmentHistory.objects.using(using).create(
                    consumer=profile,
                    area_office=area_office,
                    feeder=feeder,
                    assigned_by=actor,
                    assigned_at=now,
                    is_active=True,
                    remarks=remarks,
                )
                return profile
        except OperationalError as error:
            is_sqlite_lock = (
                connections[using].vendor == "sqlite"
                and "locked" in str(error).lower()
            )
            if not is_sqlite_lock or attempt == 9:
                raise
            time.sleep(min(0.01 * (2**attempt), 0.25))


def resolve_consumer_by_device(device_identifier):
    """Resolve a compact ESP32/MQTT device identifier to a ConsumerProfile."""
    if not device_identifier or not device_identifier.strip():
        return None
    return (
        ConsumerProfile.objects.select_related(
            "user",
            "headquarters__organization",
            "area_office",
            "feeder__substation",
        )
        .filter(
            device_identifier=device_identifier.strip(),
            application_status=ConsumerProfile.ApplicationStatus.APPROVED,
            user__is_active=True,
        )
        .first()
    )
