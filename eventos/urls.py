from django.urls import path
from . import views
from .views import (
    configuracoes_participante,
    configuracoes_organizador,
    minhas_notificacoes,
    configuracoes_notificacoes
)

urlpatterns = [
    path("", views.login, name="login"),

    path("painel/", views.painel, name="painel"),

    path(
        "participante/",
        views.painel_participante,
        name="painel_participante"),

    path(
        "organizador/",
        views.painel_organizador,
        name="painel_organizador"),

    path(
        "administrador/",
        views.painel_administrador,
        name="painel_administrador"),

    path(
        "administrador/usuarios/",
        views.gerenciar_usuarios,
        name="gerenciar_usuarios"),

    path("logout/", views.logout, name="logout"),

    path("cadastro/", views.cadastro, name="cadastro"),

    path("participante/meus-eventos/", views.meus_eventos, name="meus_eventos"),
    path("perfil/", views.meu_perfil, name="meu_perfil"),

    path(
        "participante/evento/<int:evento_id>/",
        views.detalhes_evento,
        name="detalhes_evento"),

    path(
        "participante/certificados/",
        views.meus_certificados,
        name="meus_certificados"),

    path(
        "participante/certificados/<int:certificado_id>/",
        views.abrir_certificado,
        name="abrir_certificado"),

    path(
        "participante/avaliacoes/",
        views.minhas_avaliacoes,
        name="minhas_avaliacoes"),

    path(
        "participante/galeria/",
        views.galeria_eventos,
        name="galeria_eventos"),

    path(
        "organizador/gerenciar-fotos/",
        views.gerenciar_fotos_evento,
        name="gerenciar_fotos_evento"),
    
    path(
        "organizador/eventos/",
        views.gerenciar_eventos,
        name="gerenciar_eventos"),
    
    path(
        "organizador/eventos/editar/<int:evento_id>/",
        views.editar_evento,
        name="editar_evento"),
    
    path(
        "organizador/inscricoes/",
        views.gerenciar_inscricoes,
        name="gerenciar_inscricoes"),

    path(
        "organizador/avaliacoes/",
        views.avaliacoes_eventos,
        name="avaliacoes_eventos"),

    path(
        "organizador/certificados/",
        views.gerenciar_certificados_evento,
        name="gerenciar_certificados_evento"),

    path(
        "validar-certificado/",
        views.validar_certificado,
        name="validar_certificado"),

    path(
        "administrador/eventos/",
        views.gerenciar_eventos_administrador,
        name="gerenciar_eventos_administrador"),
        
    path(
        "administrador/configuracoes/",
        views.configuracoes_administrador,
        name="configuracoes_administrador"),

    path(
        "participante/configuracoes/",
        views.configuracoes_participante,
        name="configuracoes_participante"),
    
    path(
        "organizador/configuracoes/",
        views.configuracoes_organizador,
        name="configuracoes_organizador"),

    path(
        "conta/alterar-senha/",
        views.alterar_senha,
        name="alterar_senha"),

    path(
        "conta/configuracoes/",
        views.configuracoes_conta,
        name="configuracoes_conta"),
    
    path(
        "conta/notificacoes/",
        views.minhas_notificacoes,
        name="minhas_notificacoes"),

    path(
        "conta/preferencias-notificacoes/",
        views.configuracoes_notificacoes,
        name="configuracoes_notificacoes"),

    path(
        "participante/cancelar-inscricao/",
        views.cancelar_inscricao,
        name="cancelar_inscricao"),
]