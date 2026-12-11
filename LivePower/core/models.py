import re

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q
from django.db.models.functions import Lower

from accounts.models import MANAGEMENT_ROLES


class PBSOrganization(models.Model):
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=32, unique=True, editable=False)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sequence = models.PositiveIntegerField(editable=False)
    headquarters_sequence = models.PositiveIntegerField(
        default=0,
        db_default=0,
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = (
            models.UniqueConstraint(Lower("name"), name="pbs_org_name_ci_unique"),
        )

    def save(self, *args, **kwargs):
        if not self.code:
            with transaction.atomic():
                max_sequence = (
                    PBSOrganization.objects.aggregate(
                        models.Max("sequence")
                    )["sequence__max"]
                    or 0
                )
                self.sequence = max_sequence + 1
                self.code = self._generate_code()
                super().save(*args, **kwargs)
        else:
            super().save(*args, **kwargs)

    def _generate_code(self):
        words = re.findall(r"[A-Za-z0-9]+", self.name)
        if len(words) >= 2:
            prefix = "".join(word[0] for word in words[:4]).upper()
        elif words:
            prefix = words[0][:4].upper()
        else:
            prefix = "PBS"
        candidate = f"{prefix}"
        if PBSOrganization.objects.filter(code=candidate).exists():
            suffix = 2
            while PBSOrganization.objects.filter(code=f"{prefix}{suffix}").exists():
                suffix += 1
            candidate = f"{prefix}{suffix}"
        return candidate

    def __str__(self):
        return f"{self.name} ({self.code})"


class DiscoveredDatabaseModel(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending Review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        UNAVAILABLE = "unavailable", "Unavailable"

    app_label = models.CharField(max_length=100)
    model_name = models.CharField(max_length=100)
    table_name = models.CharField(max_length=100)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    reviewed_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_database_models",
    )
    reviewed_at = models.DateTimeField(blank=True, null=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("app_label", "model_name"),
                name="unique_discovered_database_model",
            ),
        )
        ordering = ("app_label", "model_name")

    @property
    def model_key(self):
        return f"{self.app_label}.{self.model_name}"

    def __str__(self):
        return f"{self.app_label}.{self.model_name}"


class Headquarters(models.Model):
    MAX_SEQUENCE = 999

    organization = models.OneToOneField(
        PBSOrganization,
        on_delete=models.PROTECT,
        related_name="headquarters",
    )
    name = models.CharField(max_length=255, default="Faridpur Palli Bidyut Samiti (PBS)")
    code = models.CharField(max_length=32, unique=True, editable=False)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    email = models.EmailField(blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sequence = models.PositiveIntegerField(db_default=1, editable=False)
    area_office_sequence = models.PositiveIntegerField(
        default=0,
        db_default=0,
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = (
            models.UniqueConstraint(
                fields=("organization", "sequence"),
                name="headquarters_sequence_unique_per_organization",
            ),
        )

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if not self.pk and self.organization_id:
            max_existing = (
                type(self).objects.filter(organization_id=self.organization_id)
                .aggregate(models.Max("sequence"))["sequence__max"]
                or 0
            )
            current_sequence = max(self.organization.headquarters_sequence, max_existing)
            if current_sequence >= self.MAX_SEQUENCE:
                raise ValidationError(
                    f"Maximum Headquarters sequence limit ({self.MAX_SEQUENCE}) "
                    f"reached for {self.organization.name}."
                )

    def save(self, *args, **kwargs):
        if self.pk:
            existing = type(self).objects.only(
                "code", "sequence", "organization_id"
            ).get(pk=self.pk)
            if self.organization_id != existing.organization_id:
                raise ValidationError(
                    "A Headquarters cannot be moved to another PBS Organization."
                )
            self.code = existing.code
            self.sequence = existing.sequence
        else:
            with transaction.atomic():
                organization = PBSOrganization.objects.select_for_update().get(
                    pk=self.organization_id
                )
                max_existing = (
                    type(self).objects.filter(organization_id=organization.pk)
                    .aggregate(models.Max("sequence"))["sequence__max"]
                    or 0
                )
                next_sequence = max(organization.headquarters_sequence, max_existing) + 1
                if next_sequence > self.MAX_SEQUENCE:
                    raise ValidationError(
                        f"Maximum Headquarters sequence limit ({self.MAX_SEQUENCE}) "
                        f"reached for {organization.name}."
                    )
                PBSOrganization.objects.filter(pk=organization.pk).update(
                    headquarters_sequence=next_sequence
                )
                self.sequence = next_sequence
                self.code = f"{organization.code}-HQ{self.sequence:03d}"
                super().save(*args, **kwargs)
                return
        super().save(*args, **kwargs)


class AreaOffice(models.Model):
    MAX_SEQUENCE = 99

    headquarters = models.ForeignKey(
        Headquarters,
        on_delete=models.PROTECT,
        related_name="area_offices",
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=32, unique=True, editable=False)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    email = models.EmailField(blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sequence = models.PositiveIntegerField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = (
            models.UniqueConstraint(
                Lower("name"),
                name="area_office_name_ci_unique",
            ),
            models.UniqueConstraint(
                fields=("headquarters", "sequence"),
                name="area_office_sequence_unique_per_headquarters",
            ),
        )

    def clean(self):
        super().clean()
        if not self.pk and self.headquarters_id:
            max_existing = (
                type(self).objects.filter(headquarters_id=self.headquarters_id)
                .aggregate(models.Max("sequence"))["sequence__max"]
                or 0
            )
            current_sequence = max(
                self.headquarters.area_office_sequence,
                max_existing,
            )
            if current_sequence >= self.MAX_SEQUENCE:
                raise ValidationError(
                    f"Maximum Area Office sequence limit ({self.MAX_SEQUENCE}) "
                    f"reached for {self.headquarters.name}."
                )

    def save(self, *args, **kwargs):
        if self.pk:
            existing = type(self).objects.only(
                "code", "sequence", "headquarters_id"
            ).get(pk=self.pk)
            if self.headquarters_id != existing.headquarters_id:
                raise ValidationError(
                    "An Area Office cannot be moved to another Headquarters."
                )
            self.code = existing.code
            self.sequence = existing.sequence
        else:
            with transaction.atomic():
                headquarters = (
                    Headquarters.objects.select_for_update()
                    .select_related("organization")
                    .get(pk=self.headquarters_id)
                )
                max_existing = (
                    type(self).objects.filter(headquarters_id=headquarters.pk)
                    .aggregate(models.Max("sequence"))["sequence__max"]
                    or 0
                )
                next_sequence = max(
                    headquarters.area_office_sequence,
                    max_existing,
                ) + 1
                if next_sequence > self.MAX_SEQUENCE:
                    raise ValidationError(
                        f"Maximum Area Office sequence limit ({self.MAX_SEQUENCE}) "
                        f"reached for {headquarters.name}."
                    )
                Headquarters.objects.filter(pk=headquarters.pk).update(
                    area_office_sequence=next_sequence
                )
                prefix = self._code_prefix()
                self.sequence = next_sequence
                self.code = (
                    f"{headquarters.organization.code}-"
                    f"{prefix}{headquarters.sequence:03d}{self.sequence:02d}"
                )
                super().save(*args, **kwargs)
                return
        super().save(*args, **kwargs)

    def _code_prefix(self):
        words = re.findall(r"[A-Za-z0-9]+", self.name)
        if len(words) >= 2:
            prefix = "".join(word[0] for word in words[:2])
        elif words:
            prefix = words[0][:2]
        else:
            prefix = "AO"
        return prefix.upper()

    def __str__(self):
        return f"{self.name} ({self.code})"


class Substation(models.Model):
    area_office = models.ForeignKey(
        AreaOffice,
        on_delete=models.PROTECT,
        related_name="substations",
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=64, unique=True, editable=False)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    email = models.EmailField(blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sequence = models.PositiveIntegerField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = (
            models.UniqueConstraint(
                Lower("name"),
                "area_office",
                name="substation_name_ci_unique_per_area_office",
            ),
            models.UniqueConstraint(
                fields=("area_office", "sequence"),
                name="substation_sequence_unique_per_area_office",
            ),
        )

    def save(self, *args, **kwargs):
        if self.pk:
            existing = type(self).objects.only("code", "area_office_id").get(pk=self.pk)
            if self.area_office_id != existing.area_office_id:
                raise ValidationError("A Substation cannot be moved to another Area Office.")
            self.code = existing.code
        elif not self.code:
            with transaction.atomic():
                AreaOffice.objects.select_for_update().get(pk=self.area_office_id)
                self.sequence = (
                    type(self).objects.filter(area_office_id=self.area_office_id)
                    .aggregate(models.Max("sequence"))["sequence__max"]
                    or 0
                ) + 1
                self.code = f"{self.area_office.code}-SS{self.sequence:02d}"
                super().save(*args, **kwargs)
                return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class Feeder(models.Model):
    substation = models.ForeignKey(
        Substation,
        on_delete=models.PROTECT,
        related_name="feeders",
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=80, unique=True, editable=False)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    sequence = models.PositiveIntegerField(editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("code",)
        constraints = (
            models.UniqueConstraint(
                Lower("name"),
                "substation",
                name="feeder_name_ci_unique_per_substation",
            ),
            models.UniqueConstraint(
                fields=("substation", "sequence"),
                name="feeder_sequence_unique_per_substation",
            ),
        )

    def save(self, *args, **kwargs):
        if self.pk:
            existing = type(self).objects.only("code", "substation_id").get(pk=self.pk)
            if self.substation_id != existing.substation_id:
                raise ValidationError("A Feeder cannot be moved to another Substation.")
            self.code = existing.code
        elif not self.code:
            with transaction.atomic():
                Substation.objects.select_for_update().get(pk=self.substation_id)
                self.sequence = (
                    type(self).objects.filter(substation_id=self.substation_id)
                    .aggregate(models.Max("sequence"))["sequence__max"]
                    or 0
                ) + 1
                self.code = f"{self.substation.code}-F{self.sequence:02d}"
                super().save(*args, **kwargs)
                return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.code})"


class AGMAreaOfficeAssignment(models.Model):
    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="agm_area_office_assignments",
    )
    area_office = models.ForeignKey(
        AreaOffice,
        on_delete=models.PROTECT,
        related_name="agm_assignments",
    )
    assigned_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_agm_area_office_assignments",
    )
    released_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="released_agm_area_office_assignments",
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    transfer_reason = models.CharField(max_length=255, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user__username", "area_office__code")
        constraints = (
            models.UniqueConstraint(
                fields=("user", "area_office"),
                condition=Q(is_active=True),
                name="uniq_active_agm_office",
            ),
            models.CheckConstraint(
                condition=(
                    Q(start_date__isnull=True)
                    | Q(end_date__isnull=True)
                    | Q(end_date__gte=F("start_date"))
                ),
                name="agm_dates_ordered",
            ),
            models.CheckConstraint(
                condition=Q(is_active=False) | Q(end_date__isnull=True),
                name="agm_active_open_end",
            ),
        )

    def clean(self):
        super().clean()
        if self.user_id and self.user.role not in MANAGEMENT_ROLES:
            raise ValidationError(
                {"user": "Only AGM, DGM, or GM users can receive Area Office assignments."}
            )
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot precede the start date."})
        if self.is_active and self.end_date:
            raise ValidationError({"end_date": "An active assignment cannot have an end date."})

    def __str__(self):
        return f"{self.user} - {self.area_office}"


class EngineerAreaOfficeAssignment(models.Model):
    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="engineer_area_office_assignments",
    )
    area_office = models.ForeignKey(
        AreaOffice,
        on_delete=models.PROTECT,
        related_name="engineer_office_assignments",
    )
    assigned_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_engineer_area_office_assignments",
    )
    released_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="released_engineer_area_office_assignments",
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    transfer_reason = models.CharField(max_length=255, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user__username", "area_office__code")
        constraints = (
            models.UniqueConstraint(
                fields=("user", "area_office"),
                condition=Q(is_active=True),
                name="uniq_active_eng_area_office",
            ),
            models.CheckConstraint(
                condition=(
                    Q(start_date__isnull=True)
                    | Q(end_date__isnull=True)
                    | Q(end_date__gte=F("start_date"))
                ),
                name="eng_dates_ordered",
            ),
            models.CheckConstraint(
                condition=Q(is_active=False) | Q(end_date__isnull=True),
                name="eng_active_open_end",
            ),
        )

    def clean(self):
        super().clean()
        if self.user_id and self.user.role != self.user.Role.ELECTRICAL_ENGINEER:
            raise ValidationError(
                {"user": "Only Electrical Engineers can receive posting assignments."}
            )
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot precede the start date."})
        if self.is_active and self.end_date:
            raise ValidationError({"end_date": "An active assignment cannot have an end date."})

    def __str__(self):
        return f"{self.user} - {self.area_office}"
