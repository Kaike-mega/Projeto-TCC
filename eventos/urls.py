from django.urls import path
from . import views

urlpatterns = [
    path("", views.login, name="login"),
    path("painel/", views.painel, name="painel"),
    path("logout/", views.logout, name="logout"),
]