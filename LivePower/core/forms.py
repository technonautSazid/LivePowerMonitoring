from django import forms
from django.utils import timezone

from accounts.models import MANAGEMENT_ROLES

from accounts.models import User

from .models import (
    AreaOffice,
    Feeder,
    Headquarters,
    PBSOrganization,
    Substation,
)


class DatabaseTableFilterForm(forms.Form):
    search = forms.CharField(
        required=False,
        label="Search",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Search"}
        ),
    )
    role = forms.ChoiceField(
        required=False,
        choices=(("", "All roles"), *User.Role.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    area_office = forms.ModelChoiceField(
        required=False,
        queryset=AreaOffice.objects.none(),
        label="Area Office",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    office_code = forms.CharField(
        required=False,
        label="Office code",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Filter by office code"}
        ),
    )
    status = forms.ChoiceField(
        required=False,
        choices=(
            ("", "All statuses"),
            ("active", "Active"),
            ("inactive", "Inactive"),
        ),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, config, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["search"].widget.attrs["placeholder"] = config.get(
            "search_placeholder",
            "Search",
        )
        if not config.get("role_filter_field"):
            del self.fields["role"]
        if config.get("area_office_filter_field"):
            self.fields["area_office"].queryset = AreaOffice.objects.order_by("code")
        else:
            del self.fields["area_office"]
        if not config.get("office_code_filter_field"):
            del self.fields["office_code"]
        if config.get("status_filter_field"):
            self.fields["status"].label = config.get("status_label", "Record status")
            choices = config.get("status_choices")
            if choices:
                self.fields["status"].choices = (("", "All statuses"), *choices)
        else:
            del self.fields["status"]


class PBSOrganizationForm(forms.ModelForm):
    class Meta:
        model = PBSOrganization
        fields = ("name", "description", "is_active")


class HeadquartersForm(forms.ModelForm):
    class Meta:
        model = Headquarters
        fields = ("organization", "name", "address", "phone", "email", "description", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["organization"].empty_label = "Select a PBS organization"
        self.fields["name"].initial = ""
        if self.instance.pk:
            self.fields["organization"].queryset = PBSOrganization.objects.filter(
                pk=self.instance.organization_id
            )
            self.fields["organization"].disabled = True
        else:
            configured = Headquarters.objects.values_list(
                "organization_id",
                flat=True,
            )
            self.fields["organization"].queryset = PBSOrganization.objects.exclude(
                pk__in=configured
            )


class AreaOfficeForm(forms.ModelForm):
    class Meta:
        model = AreaOffice
        fields = (
            "headquarters",
            "name",
            "address",
            "phone",
            "email",
            "description",
            "is_active",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = Headquarters.objects.filter(is_active=True)
        if self.instance.pk:
            queryset = Headquarters.objects.filter(
                pk=self.instance.headquarters_id
            )
            self.fields["headquarters"].disabled = True
        self.fields["headquarters"].queryset = queryset


class OrganizationAreaOfficeCreateForm(forms.ModelForm):
    class Meta:
        model = AreaOffice
        fields = ("name", "address", "phone", "email", "description", "is_active")


def _selected_model_id(form, field_name):
    value = (
        form.data.get(form.add_prefix(field_name))
        if form.is_bound
        else form.initial.get(field_name)
    )
    if hasattr(value, "pk"):
        return value.pk
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class SubstationCreateForm(forms.ModelForm):
    organization = forms.ModelChoiceField(
        queryset=PBSOrganization.objects.none(),
        label="PBS Organization",
        empty_label="Select a PBS Organization",
        widget=forms.Select(
            attrs={"class": "form-select", "data-hierarchy-level": "organization"}
        ),
    )
    headquarters = forms.ModelChoiceField(
        queryset=Headquarters.objects.none(),
        label="Headquarters",
        empty_label="Select a Headquarters",
        widget=forms.Select(
            attrs={"class": "form-select", "data-hierarchy-level": "headquarters"}
        ),
    )

    class Meta:
        model = Substation
        fields = (
            "area_office",
            "name",
            "address",
            "phone",
            "email",
            "description",
            "is_active",
        )

    def __init__(
        self,
        *args,
        allowed_organizations=None,
        allowed_headquarters=None,
        allowed_area_offices=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        organizations = (
            allowed_organizations
            if allowed_organizations is not None
            else PBSOrganization.objects.none()
        ).filter(is_active=True)
        headquarters = (
            allowed_headquarters
            if allowed_headquarters is not None
            else Headquarters.objects.none()
        ).filter(is_active=True, organization__is_active=True)
        area_offices = (
            allowed_area_offices
            if allowed_area_offices is not None
            else AreaOffice.objects.none()
        ).filter(
            is_active=True,
            headquarters__is_active=True,
            headquarters__organization__is_active=True,
        )
        self.fields["organization"].queryset = organizations
        organization_id = _selected_model_id(self, "organization")
        self.fields["headquarters"].queryset = (
            headquarters.filter(organization_id=organization_id)
            if organization_id
            else headquarters.none()
        )
        self.fields["headquarters"].widget.attrs["disabled"] = not (
            self.fields["headquarters"].queryset.exists()
        )
        headquarters_id = _selected_model_id(self, "headquarters")
        self.fields["area_office"].queryset = (
            area_offices.filter(headquarters_id=headquarters_id)
            if headquarters_id
            else area_offices.none()
        )
        self.fields["area_office"].widget.attrs["disabled"] = not (
            self.fields["area_office"].queryset.exists()
        )
        self.fields["area_office"].widget.attrs.update(
            {"class": "form-select", "data-hierarchy-level": "area_office"}
        )
        self.order_fields(
            (
                "organization",
                "headquarters",
                "area_office",
                "name",
                "address",
                "phone",
                "email",
                "description",
                "is_active",
            )
        )

    def clean(self):
        cleaned_data = super().clean()
        organization = cleaned_data.get("organization")
        headquarters = cleaned_data.get("headquarters")
        area_office = cleaned_data.get("area_office")
        if (
            organization
            and headquarters
            and headquarters.organization_id != organization.pk
        ):
            self.add_error(
                "headquarters",
                "Select a Headquarters under this PBS Organization.",
            )
        if (
            headquarters
            and area_office
            and area_office.headquarters_id != headquarters.pk
        ):
            self.add_error(
                "area_office",
                "Select an Area Office under this Headquarters.",
            )
        return cleaned_data


class SubstationUpdateForm(forms.ModelForm):
    class Meta:
        model = Substation
        fields = ("name", "address", "phone", "email", "description", "is_active")


class FeederCreateForm(forms.ModelForm):
    organization = forms.ModelChoiceField(
        queryset=PBSOrganization.objects.none(),
        label="PBS Organization",
        empty_label="Select a PBS Organization",
        widget=forms.Select(
            attrs={"class": "form-select", "data-hierarchy-level": "organization"}
        ),
    )
    headquarters = forms.ModelChoiceField(
        queryset=Headquarters.objects.none(),
        label="Headquarters",
        empty_label="Select a Headquarters",
        widget=forms.Select(
            attrs={"class": "form-select", "data-hierarchy-level": "headquarters"}
        ),
    )
    area_office = forms.ModelChoiceField(
        queryset=AreaOffice.objects.none(),
        label="Area Office",
        empty_label="Select an Area Office",
        widget=forms.Select(
            attrs={"class": "form-select", "data-hierarchy-level": "area_office"}
        ),
    )

    class Meta:
        model = Feeder
        fields = ("substation", "name", "description", "is_active")

    def __init__(
        self,
        *args,
        allowed_organizations=None,
        allowed_headquarters=None,
        allowed_area_offices=None,
        allowed_substations=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        organizations = (
            allowed_organizations
            if allowed_organizations is not None
            else PBSOrganization.objects.none()
        ).filter(is_active=True)
        headquarters = (
            allowed_headquarters
            if allowed_headquarters is not None
            else Headquarters.objects.none()
        ).filter(is_active=True, organization__is_active=True)
        area_offices = (
            allowed_area_offices
            if allowed_area_offices is not None
            else AreaOffice.objects.none()
        ).filter(
            is_active=True,
            headquarters__is_active=True,
            headquarters__organization__is_active=True,
        )
        substations = (
            allowed_substations
            if allowed_substations is not None
            else Substation.objects.none()
        ).filter(
            is_active=True,
            area_office__is_active=True,
            area_office__headquarters__is_active=True,
            area_office__headquarters__organization__is_active=True,
        )
        self.fields["organization"].queryset = organizations
        organization_id = _selected_model_id(self, "organization")
        self.fields["headquarters"].queryset = (
            headquarters.filter(organization_id=organization_id)
            if organization_id
            else headquarters.none()
        )
        self.fields["headquarters"].widget.attrs["disabled"] = not (
            self.fields["headquarters"].queryset.exists()
        )
        headquarters_id = _selected_model_id(self, "headquarters")
        self.fields["area_office"].queryset = (
            area_offices.filter(headquarters_id=headquarters_id)
            if headquarters_id
            else area_offices.none()
        )
        self.fields["area_office"].widget.attrs["disabled"] = not (
            self.fields["area_office"].queryset.exists()
        )
        area_office_id = _selected_model_id(self, "area_office")
        self.fields["substation"].queryset = (
            substations.filter(area_office_id=area_office_id)
            if area_office_id
            else substations.none()
        )
        self.fields["substation"].widget.attrs["disabled"] = not (
            self.fields["substation"].queryset.exists()
        )
        self.fields["substation"].widget.attrs.update(
            {"class": "form-select", "data-hierarchy-level": "substation"}
        )
        self.order_fields(
            (
                "organization",
                "headquarters",
                "area_office",
                "substation",
                "name",
                "description",
                "is_active",
            )
        )

    def clean(self):
        cleaned_data = super().clean()
        organization = cleaned_data.get("organization")
        headquarters = cleaned_data.get("headquarters")
        area_office = cleaned_data.get("area_office")
        substation = cleaned_data.get("substation")
        if (
            organization
            and headquarters
            and headquarters.organization_id != organization.pk
        ):
            self.add_error(
                "headquarters",
                "Select a Headquarters under this PBS Organization.",
            )
        if (
            headquarters
            and area_office
            and area_office.headquarters_id != headquarters.pk
        ):
            self.add_error(
                "area_office",
                "Select an Area Office under this Headquarters.",
            )
        if (
            area_office
            and substation
            and substation.area_office_id != area_office.pk
        ):
            self.add_error(
                "substation",
                "Select a Substation under this Area Office.",
            )
        return cleaned_data


class FeederUpdateForm(forms.ModelForm):
    class Meta:
        model = Feeder
        fields = ("name", "description", "is_active")


class AssignmentChangeForm(forms.Form):
    effective_date = forms.DateField(
        required=False,
        initial=timezone.localdate,
        label="Effective date",
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    transfer_reason = forms.CharField(
        required=False,
        max_length=255,
        label="Transfer reason",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    remarks = forms.CharField(
        required=False,
        label="Remarks",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )

    def clean_effective_date(self):
        effective_date = self.cleaned_data.get("effective_date")
        if effective_date and effective_date > timezone.localdate():
            raise forms.ValidationError("The effective date cannot be in the future.")
        return effective_date


class AGMAreaOfficeAssignmentForm(AssignmentChangeForm):
    headquarters = forms.ModelChoiceField(
        queryset=Headquarters.objects.none(),
        widget=forms.Select(
            attrs={
                "class": "form-select",
                "onchange": (
                    "window.location.href = '?headquarters=' + "
                    "encodeURIComponent(this.value);"
                ),
            }
        ),
        label="Main Office (Headquarters)",
    )
    area_offices = forms.ModelMultipleChoiceField(
        queryset=AreaOffice.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={"class": "form-select", "size": 10}),
        label="Assigned Area Offices",
    )

    def __init__(
        self,
        *args,
        allowed_headquarters=None,
        allowed_area_offices=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.order_fields(
            ("headquarters", "area_offices", "effective_date", "transfer_reason", "remarks")
        )
        if allowed_headquarters is not None:
            self.fields["headquarters"].queryset = allowed_headquarters
        if allowed_area_offices is not None:
            self.fields["area_offices"].queryset = allowed_area_offices


class AreaOfficeTransferForm(AssignmentChangeForm):
    new_area_office = forms.ModelChoiceField(
        queryset=AreaOffice.objects.none(),
        label="Destination Area Office",
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, allowed_area_offices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(
            ("new_area_office", "effective_date", "transfer_reason", "remarks")
        )
        if allowed_area_offices is not None:
            self.fields["new_area_office"].queryset = allowed_area_offices


class AGMAssignmentFilterForm(forms.Form):
    search = forms.CharField(
        required=False,
        label="Officer name",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Search officer name"}
        ),
    )
    employee_id = forms.CharField(
        required=False,
        label="Employee/User ID",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Search unique ID"}
        ),
    )
    area_office = forms.ModelChoiceField(
        queryset=AreaOffice.objects.none(),
        required=False,
        label="Area Office",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    status = forms.ChoiceField(
        choices=(
            ("all", "All assignment statuses"),
            ("active", "Active assignments"),
            ("inactive", "Inactive assignments"),
        ),
        required=False,
        initial="all",
        label="Assignment status",
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["area_office"].queryset = AreaOffice.objects.filter(
            is_active=True,
            headquarters__is_active=True,
            headquarters__organization__is_active=True,
        ).order_by("code")


class EmployeePostingHistoryFilterForm(forms.Form):
    search = forms.CharField(
        required=False,
        label="Employee name or ID",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Search name or Employee ID"}
        ),
    )
    role = forms.ChoiceField(
        required=False,
        label="Role",
        choices=(
            ("", "All supported roles"),
            *((role, User.Role(role).label) for role in MANAGEMENT_ROLES),
            (
                User.Role.DESIGNATION_REVIEW_REQUIRED,
                User.Role.DESIGNATION_REVIEW_REQUIRED.label,
            ),
            (User.Role.ELECTRICAL_ENGINEER, "Electrical Engineer"),
        ),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    area_office = forms.ModelChoiceField(
        required=False,
        label="Area Office",
        queryset=AreaOffice.objects.all(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    status = forms.ChoiceField(
        required=False,
        label="Assignment status",
        choices=(
            ("all", "All assignments"),
            ("active", "Current"),
            ("inactive", "Previous"),
        ),
        initial="all",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    date_from = forms.DateField(
        required=False,
        label="Effective from",
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    date_to = forms.DateField(
        required=False,
        label="Effective to",
        widget=forms.DateInput(attrs={"type": "date", "class": "form-control"}),
    )
    sort = forms.ChoiceField(
        required=False,
        label="Order",
        choices=(
            ("recent", "Most recent first"),
            ("chronological", "Chronological"),
        ),
        initial="recent",
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        date_from = cleaned_data.get("date_from")
        date_to = cleaned_data.get("date_to")
        if date_from and date_to and date_from > date_to:
            self.add_error("date_to", "End of range must be on or after the start.")
        return cleaned_data


class EngineerAreaOfficeAssignmentForm(AssignmentChangeForm):
    area_offices = forms.ModelMultipleChoiceField(
        queryset=AreaOffice.objects.none(),
        required=False,
        label="Assigned Area Offices",
        widget=forms.SelectMultiple(
            attrs={"class": "form-select", "size": 10}
        ),
    )

    def __init__(self, *args, allowed_area_offices=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(
            ("area_offices", "effective_date", "transfer_reason", "remarks")
        )
        if allowed_area_offices is not None:
            self.fields["area_offices"].queryset = allowed_area_offices


class EngineerAreaOfficeAssignmentFilterForm(forms.Form):
    search = forms.CharField(
        required=False,
        label="Engineer name",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Search engineer name"}
        ),
    )
    employee_id = forms.CharField(
        required=False,
        label="Employee/User ID",
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "Search unique ID"}
        ),
    )
    area_office = forms.ModelChoiceField(
        required=False,
        label="Area Office",
        queryset=AreaOffice.objects.all(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    status = forms.ChoiceField(
        required=False,
        initial="all",
        label="Assignment status",
        choices=(
            ("all", "All assignment statuses"),
            ("active", "Active assignments"),
            ("inactive", "Inactive assignments"),
        ),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
