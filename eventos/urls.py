
from django.urls import path
from . import views

urlpatterns = [
    path("", views.login, name="login"),

    path("painel/", views.painel, name="painel"),

    path(
        "participante/",
        views.painel_participante,
        name="painel_participante"
    ),

    path(
        "participante/inscrever/",
        views.inscrever_evento,
        name="inscrever_evento"
    ),

    path(
        "organizador/",
        views.painel_organizador,
        name="painel_organizador"
    ),

    path(
        "administrador/",
        views.painel_administrador,
        name="painel_administrador"
    ),

    path(
        "administrador/usuarios/",
        views.gerenciar_usuarios,
        name="gerenciar_usuarios"
    ),

    path("logout/", views.logout, name="logout"),

    path("cadastro/", views.cadastro, name="cadastro"),

    path("perfil/", views.meu_perfil, name="meu_perfil"),
]
