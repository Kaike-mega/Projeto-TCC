from django.urls import path
from . import views

urlpatterns = [
    path("", views.login, name="login"),
    path("painel/", views.painel, name="painel"),

    # Participante
    path(
        "participante/",
        views.painel_participante,
        name="painel_participante"
    ),

    # Organizador
    path(
        "organizador/",
        views.painel_organizador,
        name="painel_organizador"
    ),
    path(
        "organizador/eventos/",
        views.gerenciar_eventos,
        name="gerenciar_eventos"
    ),
    path(
        "organizador/eventos/novo/",
        views.criar_evento,
        name="criar_evento"
    ),
    path(
        "organizador/eventos/<int:evento_id>/editar/",
        views.editar_evento,
        name="editar_evento"
    ),
    path(
        "organizador/eventos/<int:evento_id>/excluir/",
        views.excluir_evento,
        name="excluir_evento"
    ),
    path(
        "organizador/inscricoes/",
        views.gerenciar_inscricoes,
        name="gerenciar_inscricoes"
    ),
    path(
        "organizador/inscricoes/<int:inscricao_id>/status/",
        views.alterar_status_inscricao,
        name="alterar_status_inscricao"
    ),
    path(
        "organizador/presenca/",
        views.controle_presenca,
        name="controle_presenca"
    ),
    path(
        "organizador/presenca/<int:inscricao_id>/alternar/",
        views.alternar_presenca,
        name="alternar_presenca"
    ),
    path(
        "organizador/presenca/confirmar-todos/",
        views.confirmar_todas_presencas,
        name="confirmar_todas_presencas"
    ),
    path(
        "organizador/certificados/",
        views.gerenciar_certificados,
        name="gerenciar_certificados"
    ),
    path(
        "organizador/certificados/emitir/<int:inscricao_id>/",
        views.emitir_certificado_individual,
        name="emitir_certificado_individual"
    ),
    path(
        "organizador/certificados/emitir-lote/",
        views.emitir_certificados_lote,
        name="emitir_certificados_lote"
    ),
    path(
        "organizador/certificados/<int:certificado_id>/revogar/",
        views.revogar_certificado,
        name="revogar_certificado"
    ),
    path(
        "organizador/certificados/<int:certificado_id>/reativar/",
        views.reativar_certificado,
        name="reativar_certificado"
    ),

    # Organizador - Galeria de Fotos
    path(
        "organizador/galeria/",
        views.gerenciar_galeria,
        name="gerenciar_galeria"
    ),
    path(
        "organizador/galeria/upload/",
        views.upload_fotos_galeria,
        name="upload_fotos_galeria"
    ),
    path(
        "organizador/galeria/<int:foto_id>/excluir/",
        views.excluir_foto_galeria,
        name="excluir_foto_galeria"
    ),

    # Organizador - Consulta de Avaliações
    path(
        "organizador/avaliacoes/",
        views.consultar_avaliacoes,
        name="consultar_avaliacoes"
    ),

    # Certificados Públicos / Download
    path(
        "certificados/<str:codigo_validacao>/download/",
        views.baixar_certificado,
        name="baixar_certificado"
    ),
    path(
        "certificados/validar/",
        views.validar_certificado,
        name="validar_certificado"
    ),
    path(
        "certificados/validar/<str:codigo>/",
        views.validar_certificado,
        name="validar_certificado_codigo"
    ),

    # Administrador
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

    # Perfil e Sessão
    path("perfil/", views.meu_perfil, name="meu_perfil"),
    path("logout/", views.logout, name="logout"),
    path("cadastro/", views.cadastro, name="cadastro"),

]
