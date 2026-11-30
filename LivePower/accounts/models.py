from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", self.model.Role.SYSTEM_ADMINISTRATOR)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        SYSTEM_ADMINISTRATOR = "system_administrator", "System Administrator"
        AGM_DGM = "agm_dgm", "AGM / DGM"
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

    objects = UserManager()

    def __str__(self):
        return self.username


PUBLIC_REGISTRATION_ROLES = tuple(
    (value, label)
    for value, label in User.Role.choices
    if value != User.Role.SYSTEM_ADMINISTRATOR
)


class RegistrationRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    full_name = models.CharField(max_length=255)
    username = models.CharField(max_length=150)
    email = models.EmailField(max_length=254)
    phone_number = models.CharField(max_length=32)
    requested_role = models.CharField(max_length=32, choices=PUBLIC_REGISTRATION_ROLES)
    address = models.TextField(blank=True)
    reason = models.TextField(blank=True)
    password_digest = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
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
        )

    def __str__(self):
        return f"{self.username} - {self.get_status_display()}"
