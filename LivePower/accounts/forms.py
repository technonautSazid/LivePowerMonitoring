from django import forms
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.contrib.auth.password_validation import validate_password

from .models import PUBLIC_REGISTRATION_ROLES, RegistrationRequest, User
from .permissions import sync_registration_review_permission


class LoginForm(AuthenticationForm):
    role = forms.ChoiceField(
        label="Role",
        choices=User.Role.choices,
    )

    def clean(self):
        try:
            cleaned_data = super().clean()
        except ValidationError:
            username = self.cleaned_data.get("username")
            password = self.cleaned_data.get("password")
            user = User.objects.filter(username=username).first() if username else None
            if user and password and user.check_password(password) and not user.is_active:
                raise ValidationError(
                    "This account is inactive. Contact the System Administrator."
                )
            request = (
                RegistrationRequest.objects.filter(username__iexact=username)
                .order_by("-created_at")
                .first()
                if username
                else None
            )
            if (
                request
                and request.status == RegistrationRequest.Status.PENDING
                and password
                and request.password_digest
                and check_password(password, request.password_digest)
            ):
                raise ValidationError(
                    "Your registration request is pending administrator approval."
                )
            raise

        selected_role = cleaned_data.get("role")
        if selected_role and self.user_cache.role != selected_role:
            raise ValidationError(
                "The selected role does not match this account's assigned role."
            )
        return cleaned_data


class AdminUserCreationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "role", "is_active")


class UserCreateForm(forms.ModelForm):
    password = forms.CharField(
        label="Temporary password",
        widget=forms.PasswordInput,
        strip=False,
    )

    class Meta:
        model = User
        fields = ("username", "email", "role", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True

    def clean_password(self):
        password = self.cleaned_data["password"]
        candidate = User(
            username=self.cleaned_data.get("username", ""),
            email=self.cleaned_data.get("email", ""),
        )
        validate_password(password, candidate)
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password"])
        if commit:
            user.save()
            sync_registration_review_permission(user)
        return user


class UserUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = (
            "username",
            "email",
            "first_name",
            "last_name",
            "role",
            "is_active",
        )

    def __init__(self, *args, **kwargs):
        current_user = kwargs.pop("current_user", None)
        super().__init__(*args, **kwargs)
        if current_user is not None and current_user.pk == self.instance.pk:
            self.fields["role"].disabled = True

    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            user.save()
            sync_registration_review_permission(user)
        return user


class RegistrationRequestForm(forms.Form):
    full_name = forms.CharField(label="Full name", max_length=255)
    username = forms.CharField(
        max_length=150,
        validators=User._meta.get_field("username").validators,
    )
    email = forms.EmailField(label="Email address", max_length=254)
    phone_number = forms.CharField(label="Phone number", max_length=32)
    requested_role = forms.ChoiceField(
        label="Requested role",
        choices=PUBLIC_REGISTRATION_ROLES,
    )
    password = forms.CharField(
        widget=forms.PasswordInput,
        strip=False,
    )
    confirm_password = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput,
        strip=False,
    )
    address = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    reason = forms.CharField(
        label="Reason for registration",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("An account already uses this username.")
        if RegistrationRequest.objects.filter(
            username__iexact=username,
            status=RegistrationRequest.Status.PENDING,
        ).exists():
            raise ValidationError("A request for this username is already pending.")
        return username

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account already uses this email address.")
        if RegistrationRequest.objects.filter(
            email__iexact=email,
            status=RegistrationRequest.Status.PENDING,
        ).exists():
            raise ValidationError("A request for this email address is already pending.")
        return email

    def clean_phone_number(self):
        phone_number = self.cleaned_data["phone_number"]
        digit_count = sum(character.isdigit() for character in phone_number)
        if not 7 <= digit_count <= 15:
            raise ValidationError("Enter a phone number containing 7 to 15 digits.")
        return phone_number

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")
        if password and confirm_password and password != confirm_password:
            self.add_error("confirm_password", "The passwords do not match.")

        if password:
            full_name = cleaned_data.get("full_name", "").split(maxsplit=1)
            candidate = User(
                username=cleaned_data.get("username", ""),
                email=cleaned_data.get("email", ""),
                first_name=full_name[0] if full_name else "",
                last_name=full_name[1] if len(full_name) > 1 else "",
            )
            try:
                validate_password(password, candidate)
            except ValidationError as error:
                self.add_error("password", error)
        return cleaned_data

    def save(self):
        if not self.is_valid():
            raise ValueError("The registration request form must be valid before saving.")

        return RegistrationRequest.objects.create(
            full_name=self.cleaned_data["full_name"],
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            phone_number=self.cleaned_data["phone_number"],
            requested_role=self.cleaned_data["requested_role"],
            address=self.cleaned_data["address"],
            reason=self.cleaned_data["reason"],
            password_digest=make_password(self.cleaned_data["password"]),
        )
