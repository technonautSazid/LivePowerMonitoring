from django.urls import path
from django.contrib.auth.views import LogoutView

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.CommonLoginView.as_view(), name="login"),
    path("register/", views.register, name="register"),
    path("logout/", LogoutView.as_view(next_page="accounts:login"), name="logout"),
    path("profile/", views.profile, name="profile"),
    path("users/", views.user_list, name="user_list"),
    path("users/add/", views.user_create, name="user_create"),
    path("users/<int:pk>/edit/", views.user_update, name="user_update"),
    path(
        "registration-requests/",
        views.registration_request_list,
        name="registration_request_list",
    ),
    path(
        "registration-requests/<int:pk>/",
        views.registration_request_detail,
        name="registration_request_detail",
    ),
    path(
        "registration-requests/<int:pk>/approve/",
        views.approve_registration_request,
        name="approve_registration_request",
    ),
    path(
        "registration-requests/<int:pk>/reject/",
        views.reject_registration_request,
        name="reject_registration_request",
    ),
]