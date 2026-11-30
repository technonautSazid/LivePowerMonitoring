from django.contrib.auth.models import Permission

from .models import User


REGISTRATION_REVIEW_PERMISSION = "accounts.review_registration_request"


def sync_registration_review_permission(user):
    if not user.pk:
        return

    permission = Permission.objects.get(
        content_type__app_label="accounts",
        content_type__model="registrationrequest",
        codename="review_registration_request",
    )
    if user.role == User.Role.SYSTEM_ADMINISTRATOR:
        user.user_permissions.add(permission)
    else:
        user.user_permissions.remove(permission)
