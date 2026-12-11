from django.urls import path
from django.contrib.auth.views import LogoutView

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.CommonLoginView.as_view(), name="login"),
    path("register/", views.register, name="register"),
    path(
        "register/area-offices/",
        views.register_area_office_options,
        name="register_area_office_options",
    ),
    path("logout/", LogoutView.as_view(next_page="accounts:login"), name="logout"),
    path("profile/", views.profile, name="profile"),
    path("users/", views.user_list, name="user_list"),
    path("employees/", views.user_list, name="employee_list"),
    path("users/add/", views.user_create, name="user_create"),
    path("users/<int:pk>/edit/", views.user_update, name="user_update"),
    path("consumers/", views.consumer_list, name="consumer_list"),
    path(
        "consumers/feeder-options/",
        views.consumer_feeder_options,
        name="consumer_feeder_options",
    ),
    path("consumers/<int:pk>/", views.consumer_detail, name="consumer_detail"),
    path("consumers/<int:pk>/edit/", views.consumer_update, name="consumer_update"),
    path("users/<int:pk>/promote/", views.employee_promote, name="employee_promote"),
    path(
        "users/<int:pk>/promotions/",
        views.employee_promotion_history,
        name="employee_promotion_history",
    ),
    path("promotions/", views.promotion_history, name="promotion_history"),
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