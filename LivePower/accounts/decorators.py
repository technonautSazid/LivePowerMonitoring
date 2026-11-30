from functools import wraps

from django.contrib.auth.decorators import permission_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .models import User
from .permissions import REGISTRATION_REVIEW_PERMISSION


def role_required(*roles):
    allowed_roles = set(roles)

    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.role not in allowed_roles:
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapped_view

    return decorator


def module_access_required(module_slug):
    from .roles import MODULE_ACCESS

    return role_required(*MODULE_ACCESS[module_slug])


def registration_review_required(view_func):
    permission_checked_view = permission_required(
        REGISTRATION_REVIEW_PERMISSION,
        raise_exception=True,
    )(view_func)
    return role_required(User.Role.SYSTEM_ADMINISTRATOR)(permission_checked_view)
