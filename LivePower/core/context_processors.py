from accounts.models import User
from accounts.roles import MODULE_ACCESS, MODULES


def navigation(request):
    if not request.user.is_authenticated:
        return {"navigation_modules": (), "is_system_administrator": False}

    role = request.user.role
    available_modules = tuple(
        (slug, title)
        for slug, title in MODULES
        if role in MODULE_ACCESS[slug]
    )
    return {
        "navigation_modules": available_modules,
        "is_system_administrator": role == User.Role.SYSTEM_ADMINISTRATOR,
    }
