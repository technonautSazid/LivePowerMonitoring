from django.urls import path
from . import views
urlpatterns = [
    path('accounts/', views.accounts),
    path('', views.accounts),
    path('index/', views.index)

]