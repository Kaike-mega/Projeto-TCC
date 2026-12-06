import io
import time
import uuid
from datetime import datetime
from functools import wraps
from urllib.parse import quote

import requests
from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render as django_render
from django.utils import timezone
from PIL import Image, UnidentifiedImageError
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


_CAMPOS_DATA_SUPABASE = {"data_inicio", "data_fim", "data_foto"}
_BUCKET_FOTOS_EVENTOS = "fotos-eventos"


def _validar_imagem_capa(imagem):
    if imagem.size > 5 * 1024 * 1024:
        raise ValueError("A imagem deve ter no máximo 5 MB.")

    try:
        imagem.seek(0)
        with Image.open(imagem) as imagem_pil:
            formato = imagem_pil.format
            imagem_pil.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        Image.DecompressionBombError,
    ) as erro:
        raise ValueError(
            "Arquivo inválido. Envie uma imagem JPG, PNG ou WEBP."
        ) from erro

    formatos = {
        "JPEG": ("jpg", "image/jpeg"),
        "PNG": ("png", "image/png"),
        "WEBP": ("webp", "image/webp"),
    }

    if formato not in formatos:
        raise ValueError("Envie uma imagem JPG, PNG ou WEBP.")

    imagem.seek(0)
    return formatos[formato]


def _upload_imagem_capa(imagem, evento_id, access_token, extensao, tipo_mime):
    caminho = f"{evento_id}/capa-{uuid.uuid4().hex}.{extensao}"
    url_storage = (
        f"{settings.SUPABASE_URL}/storage/v1/object/"
        f"{_BUCKET_FOTOS_EVENTOS}/{caminho}"
    )

    resposta = requests.post(
        url_storage,
        headers={
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": tipo_mime,
        },
        data=imagem.read(),
        timeout=30,
    )

    if resposta.status_code not in (200, 201):
        resposta.raise_for_status()
        raise requests.HTTPError(
            f"Falha ao enviar imagem de capa ({resposta.status_code})."
        )

    url_publica = (
        f"{settings.SUPABASE_URL}/storage/v1/object/public/"
        f"{_BUCKET_FOTOS_EVENTOS}/{quote(caminho, safe='/')}"
    )
    return caminho, url_publica


def _remover_imagem_capa(caminho, access_token):
    resposta = requests.delete(
        f"{settings.SUPABASE_URL}/storage/v1/object/"
        f"{_BUCKET_FOTOS_EVENTOS}/{caminho}",
        headers={
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {access_token}",
        },
        timeout=20,
    )

    if resposta.status_code not in (200, 204):
        resposta.raise_for_status()
        raise requests.HTTPError(
            f"Falha ao remover imagem de capa ({resposta.status_code})."
        )


def _limpar_imagem_capa(request, caminho, access_token):
    if not caminho:
        return

    try:
        _remover_imagem_capa(caminho, access_token)
    except requests.RequestException:
        messages.warning(
            request,
            "Não foi possível remover a imagem não vinculada ao evento.",
        )


def _normalizar_datas(valor, campo=None):
    if isinstance(valor, dict):
        return {
            chave: _normalizar_datas(item, chave)
            for chave, item in valor.items()
        }

    if isinstance(valor, list):
        return [_normalizar_datas(item, campo) for item in valor]

    if isinstance(valor, tuple):
        return tuple(_normalizar_datas(item, campo) for item in valor)

    if (
        isinstance(valor, str)
        and campo
        and (
            campo in _CAMPOS_DATA_SUPABASE
            or campo.endswith(("_em", "_at"))
        )
    ):
        try:
            valor_iso = (
                f"{valor[:-1]}+00:00"
                if valor.endswith("Z")
                else valor
            )
            return datetime.fromisoformat(valor_iso)
        except ValueError:
            return valor

    return valor


def _normalizar_url_assinada(link):
    if link.startswith(("http://", "https://")):
        return link

    caminho = link.lstrip("/")
    if caminho.startswith("storage/v1/"):
        return f"{settings.SUPABASE_URL}/{caminho}"

    return f"{settings.SUPABASE_URL}/storage/v1/{caminho}"


def render(request, template_name, context=None, *args, **kwargs):
    contexto_normalizado = _normalizar_datas(context or {})
    return django_render(
        request,
        template_name,
        contexto_normalizado,
        *args,
        **kwargs,
    )


def renovar_token_supabase(request):
    access_token = request.session.get("supabase_access_token")
    refresh_token = request.session.get("supabase_refresh_token")
    expiracao = request.session.get("supabase_expires_at", 0)

    # Se não existe sessão, deixa a verificação de acesso
    # de cada página cuidar do redirecionamento.
    if not access_token:
        return None

    # Renova o token um minuto antes da expiração.
    try:
        expiracao = float(expiracao)
    except (TypeError, ValueError):
        expiracao = 0

    if time.time() < expiracao:
        return None

    if not refresh_token:
        request.session.flush()
        messages.warning(
            request,
            "Sua sessão expirou. Faça login novamente."
        )
        return redirect("login")

    try:
        resposta = requests.post(
            f"{settings.SUPABASE_URL}/auth/v1/token?grant_type=refresh_token",
            headers={
                "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                "Content-Type": "application/json",
            },
            json={
                "refresh_token": refresh_token,
            },
            timeout=15,
        )

        resposta.raise_for_status()
        dados = resposta.json()

        novo_access_token = dados.get("access_token")
        novo_refresh_token = dados.get("refresh_token")
        tempo_expiracao = dados.get("expires_in", 3600)

        if not novo_access_token or not novo_refresh_token:
            raise ValueError("Resposta de renovação inválida.")

        request.session["supabase_access_token"] = novo_access_token
        request.session["supabase_refresh_token"] = novo_refresh_token

        # Renova 60 segundos antes da expiração real.
        request.session["supabase_expires_at"] = (
            time.time() + int(tempo_expiracao) - 60
        )

        return None

    except (requests.exceptions.RequestException, ValueError):
        request.session.flush()

        messages.warning(
            request,
            "Não foi possível renovar sua sessão. Faça login novamente."
        )

        return redirect("login")

def exigir_papel(*papeis_permitidos):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):

            # Verifica e renova o token do Supabase
            renovacao = renovar_token_supabase(request)

            if renovacao:
                return renovacao

            # Verifica se existe usuário autenticado
            usuario_id = request.session.get("usuario_id")

            if not usuario_id:
                messages.warning(
                    request,
                    "Faça login para acessar esta página."
                )
                return redirect("login")

            # Verifica se o papel possui autorização
            papel = request.session.get("papel")

            if papel not in papeis_permitidos:
                messages.error(
                    request,
                    "Você não tem permissão para acessar esta página."
                )
                return redirect("painel")

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator

def login(request):

    if request.method == "POST":

        email = request.POST.get("email", "").strip()
        senha = request.POST.get("senha", "")
        perfil_escolhido = request.POST.get("perfil", "")

        if not email or not senha or not perfil_escolhido:
            messages.error(request, "Preencha todos os campos.")
            return render(request, "eventos/login.html")

        if perfil_escolhido not in [
            "PARTICIPANTE",
            "ORGANIZADOR",
            "ADMINISTRADOR"
        ]:
            messages.error(request, "Perfil inválido.")
            return render(request, "eventos/login.html")

        try:
            # 1. Autenticar no Supabase Auth

            resposta = requests.post(
                f"{settings.SUPABASE_URL}/auth/v1/token",
                params={"grant_type": "password"},
                headers={
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Content-Type": "application/json"
                },
                json={
                    "email": email,
                    "password": senha
                },
                timeout=15
            )

            if resposta.status_code != 200:
                try:
                    erro_supabase = resposta.json()
                except ValueError:
                    erro_supabase = {}
                    
                print(
                    "[LOGIN - SUPABASE]",
                    "Status:", resposta.status_code,
                    "Erro:", erro_supabase.get("msg")
                    or erro_supabase.get("message")
                    or erro_supabase.get("error_description")
                    or erro_supabase.get("error")
                    or "Sem descrição"
                )
                
                messages.error(
                    request,
                    "E-mail ou senha incorretos."
                )
                return render(request, "eventos/login.html")

            dados = resposta.json()

            usuario_id = dados["user"]["id"]
            access_token = dados["access_token"]

            # 2. Consultar o papel verdadeiro do usuário

            resposta_papel = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/papeis_usuario",
                headers={
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}"
                },
                params={
                    "usuario_id": f"eq.{usuario_id}",
                    "select": "papel"
                },
                timeout=15
            )

            if resposta_papel.status_code != 200:
                messages.error(
                    request,
                    "Não foi possível consultar seu perfil."
                )
                return render(request, "eventos/login.html")

            papeis = resposta_papel.json()

            if not papeis:
                messages.error(
                    request,
                    "Seu usuário ainda não possui um papel cadastrado."
                )
                return render(request, "eventos/login.html")

            papel_real = papeis[0]["papel"]

            # 3. Conferir o perfil selecionado

            if perfil_escolhido != papel_real:
                messages.error(
                    request,
                    "O perfil selecionado não corresponde à sua conta."
                )
                return render(request, "eventos/login.html")

            # 4. Criar a sessão no Django

            request.session.cycle_key()

            request.session["usuario_id"] = usuario_id
            request.session["papel"] = papel_real
            request.session["supabase_access_token"] = access_token
            request.session["supabase_refresh_token"] = dados.get("refresh_token")
            request.session["usuario_email"] = dados["user"]["email"]
            metadados_usuario = dados["user"].get("user_metadata") or {}
            request.session["nome_usuario"] = (
                metadados_usuario.get("nome_completo")
                or metadados_usuario.get("nome")
                or ""
            )
            
            # Salvar o horário de expiração do token
            request.session["supabase_expires_at"] = (
                time.time() + int(dados.get("expires_in", 3600)) - 60
            )

            # 5. Encaminhar para uma página temporária

            return redirect("painel")

        except requests.RequestException:
            messages.error(
                request,
                "Não foi possível conectar ao servidor. Tente novamente."
            )

        except (KeyError, ValueError, TypeError):
            messages.error(
                request,
                "Ocorreu um problema ao processar a autenticação."
            )

    return render(request, "eventos/login.html")


def painel(request):

    papel = request.session.get("papel")

    paineis = {
        "PARTICIPANTE": "painel_participante",
        "ORGANIZADOR": "painel_organizador",
        "ADMINISTRADOR": "painel_administrador",
    }

    if not request.session.get("usuario_id"):
        return redirect("login")

    destino = paineis.get(papel)

    if not destino:
        request.session.flush()
        return redirect("login")

    return redirect(destino)


def verificar_acesso(request, papel_necessario):

    if not request.session.get("usuario_id"):
        return redirect("login")

    if request.session.get("papel") != papel_necessario:
        return redirect("painel")

    return None


def _buscar_nome_usuario(request, headers, usuario_id):
    nome_usuario = request.session.get("nome_usuario", "")

    try:
        resposta = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/perfis",
            headers=headers,
            params={
                "select": "nome_completo",
                "id": f"eq.{usuario_id}",
            },
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(request, "Não foi possível carregar seu nome.")
            return nome_usuario

        perfis = resposta.json()
        if isinstance(perfis, list) and perfis:
            nome_perfil = perfis[0].get("nome_completo")
            if nome_perfil:
                request.session["nome_usuario"] = nome_perfil
                return nome_perfil

        messages.error(request, "Seu nome não está disponível no perfil.")
    except requests.RequestException:
        messages.error(request, "Não foi possível conectar ao Supabase.")

    return nome_usuario


@exigir_papel("PARTICIPANTE")
def painel_participante(request):
    renovacao = renovar_token_supabase(request)

    if renovacao:
        return renovacao

    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        # Buscar inscrições do participante
        resposta_inscricoes = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "select": (
                    "id,status,presenca_confirmada,inscrito_em,"
                    "eventos(id,titulo,local,data_inicio,data_fim,status)"
                ),
                "participante_id": f"eq.{usuario_id}",
                "order": "inscrito_em.desc",
            },
            timeout=15,
        )

        if resposta_inscricoes.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar suas inscrições."
            )
            return render(
                request,
                "eventos/participante/dashboard.html",
                {"erro_dashboard": True},
            )

        inscricoes = resposta_inscricoes.json()

        # Buscar certificados não revogados
        resposta_certificados = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={
                "select": "id,revogado,inscricoes!inner(participante_id)",
                "inscricoes.participante_id": f"eq.{usuario_id}",
                "revogado": "eq.false",
            },
            timeout=15,
        )

        if resposta_certificados.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar seus certificados."
            )
            return render(
                request,
                "eventos/participante/dashboard.html",
                {"erro_dashboard": True},
            )

        certificados = resposta_certificados.json()

        # Calcular informações reais
        total_eventos = len(inscricoes)

        total_participacoes = sum(
            1 for inscricao in inscricoes
            if inscricao["presenca_confirmada"] is True
        )

        total_certificados = len(certificados)

        contexto = {
            "nome_usuario": _buscar_nome_usuario(
                request, headers, usuario_id
            ),
            "total_eventos": total_eventos,
            "total_participacoes": total_participacoes,
            "total_certificados": total_certificados,
            "inscricoes": inscricoes,
        }

        return render(
            request,
            "eventos/participante/dashboard.html",
            contexto,
        )

    except requests.RequestException:
        messages.error(
            request,
            "Não foi possível conectar ao Supabase."
        )

        return render(
            request,
            "eventos/participante/dashboard.html",
            {"erro_dashboard": True},
        )

@exigir_papel("PARTICIPANTE")
def configuracoes_participante(request):
    return render(
        request,
        "eventos/participante/configuracoes.html"
    )

@exigir_papel("ORGANIZADOR")
def painel_organizador(request):
    renovacao = renovar_token_supabase(request)

    if renovacao:
        return renovacao

    acesso = verificar_acesso(request, "ORGANIZADOR")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        resposta = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,descricao,local,data_inicio,data_fim,status,limite_vagas,inscricoes(id,status,presenca_confirmada)",
                "organizador_id": f"eq.{usuario_id}",
                "order": "criado_em.desc",
            },
            timeout=15
        )

        if resposta.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar seus eventos."
            )
            return render(
                request,
                "eventos/organizador/dashboard.html"
            )

        eventos = resposta.json()

        total_eventos = len(eventos)

        total_publicados = sum(
            1 for evento in eventos
            if evento["status"] == "PUBLICADO"
        )

        total_inscricoes = sum(
            len(evento.get("inscricoes") or [])
            for evento in eventos
        )

        total_participacoes = sum(
            1
            for evento in eventos
            for inscricao in (evento.get("inscricoes") or [])
            if inscricao["presenca_confirmada"] is True
        )

        contexto = {
            "nome_usuario": _buscar_nome_usuario(
                request, headers, usuario_id
            ),
            "eventos": eventos,
            "total_eventos": total_eventos,
            "total_publicados": total_publicados,
            "total_inscricoes": total_inscricoes,
            "total_participacoes": total_participacoes,
        }

        return render(
            request,
            "eventos/organizador/dashboard.html",
            contexto
        )

    except requests.RequestException:
        messages.error(
            request,
            "Erro ao conectar com o Supabase."
        )

        return render(
            request,
            "eventos/organizador/dashboard.html"
        )

@exigir_papel("ORGANIZADOR")
def configuracoes_organizador(request):
    return render(
        request,
        "eventos/organizador/configuracoes.html"
    )

@exigir_papel("ADMINISTRADOR")
def painel_administrador(request):
    renovacao = renovar_token_supabase(request)

    if renovacao:
        return renovacao

    acesso = verificar_acesso(request, "ADMINISTRADOR")

    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")
    usuario_id = request.session.get("usuario_id")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        resposta_papeis = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/papeis_usuario",
            headers=headers,
            params={
                "select": "usuario_id,papel",
            },
            timeout=15
        )

        resposta_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,local,data_inicio,status",
                "order": "criado_em.desc",
            },
            timeout=15
        )

        if resposta_papeis.status_code != 200 or resposta_eventos.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar os dados administrativos."
            )
            return render(
                request,
                "eventos/administrador/dashboard.html"
            )

        papeis = resposta_papeis.json()
        eventos = resposta_eventos.json()

        total_usuarios = len(papeis)

        total_participantes = sum(
            1 for usuario in papeis
            if usuario["papel"] == "PARTICIPANTE"
        )

        total_organizadores = sum(
            1 for usuario in papeis
            if usuario["papel"] == "ORGANIZADOR"
        )

        total_administradores = sum(
            1 for usuario in papeis
            if usuario["papel"] == "ADMINISTRADOR"
        )

        total_eventos = len(eventos)

        contexto = {
            "nome_usuario": _buscar_nome_usuario(
                request, headers, usuario_id
            ),
            "total_usuarios": total_usuarios,
            "total_participantes": total_participantes,
            "total_organizadores": total_organizadores,
            "total_administradores": total_administradores,
            "total_eventos": total_eventos,
            "eventos": eventos,
        }

        return render(
            request,
            "eventos/administrador/dashboard.html",
            contexto
        )

    except requests.RequestException:
        messages.error(
            request,
            "Erro ao conectar com o Supabase."
        )

        return render(
            request,
            "eventos/administrador/dashboard.html"
        )

@exigir_papel("ADMINISTRADOR")
def gerenciar_usuarios(request):
    acesso = verificar_acesso(request, "ADMINISTRADOR")

    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    if request.method == "POST":
        usuario_id = request.POST.get("usuario_id", "").strip()
        novo_papel = request.POST.get("papel", "").strip()

        if not usuario_id:
            messages.error(request, "Usuário inválido.")
            return redirect("gerenciar_usuarios")

        if novo_papel not in ["PARTICIPANTE", "ORGANIZADOR"]:
            messages.error(request, "Nível de acesso inválido.")
            return redirect("gerenciar_usuarios")

        try:
            resposta = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/rpc/alterar_papel_usuario",
                headers=headers,
                json={
                    "p_usuario_id": usuario_id,
                    "p_novo_papel": novo_papel,
                },
                timeout=15,
            )

            if resposta.status_code in [200, 204]:
                messages.success(
                    request,
                    "Nível de acesso atualizado com sucesso."
                )
            else:
                messages.error(
                    request,
                    "Não foi possível alterar o nível de acesso."
                )

        except requests.RequestException:
            messages.error(
                request,
                "Erro ao conectar com o Supabase."
            )

        return redirect("gerenciar_usuarios")

    try:
        # Busca os papéis cadastrados
        resposta_papeis = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/papeis_usuario",
            headers=headers,
            params={
                "select": "usuario_id,papel,atualizado_em",
                "order": "atualizado_em.desc",
            },
            timeout=15,
        )

        if resposta_papeis.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar os usuários."
            )
            return render(
                request,
                "eventos/administrador/usuarios.html",
                {"usuarios": []},
            )

        usuarios = resposta_papeis.json()

        # Busca os perfis correspondentes
        ids_usuarios = list({
            usuario["usuario_id"]
            for usuario in usuarios
            if usuario.get("usuario_id")
        })

        perfis_por_id = {}

        if ids_usuarios:
            ids_formatados = ",".join(ids_usuarios)

            resposta_perfis = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/perfis",
                headers=headers,
                params={
                    "select": "id,nome_completo,email",
                    "id": f"in.({ids_formatados})",
                },
                timeout=15,
            )

            if resposta_perfis.status_code == 200:
                perfis = resposta_perfis.json()

                perfis_por_id = {
                    perfil["id"]: perfil
                    for perfil in perfis
                }
            else:
                messages.warning(
                    request,
                    "Os papéis foram carregados, mas não foi possível "
                    "consultar os dados dos perfis."
                )

        # Junta os dados do perfil com o papel
        for usuario in usuarios:
            perfil = perfis_por_id.get(
                usuario.get("usuario_id"),
                {}
            )

            usuario["nome_completo"] = perfil.get(
                "nome_completo",
                "Nome não disponível"
            )

            usuario["email"] = perfil.get(
                "email",
                "E-mail não disponível"
            )

        return render(
            request,
            "eventos/administrador/usuarios.html",
            {"usuarios": usuarios},
        )

    except requests.RequestException:
        messages.error(
            request,
            "Erro ao conectar com o Supabase."
        )

        return render(
            request,
            "eventos/administrador/usuarios.html",
            {"usuarios": []},
        )

    

def logout(request):
    access_token = request.session.get("supabase_access_token")

    if access_token:
        headers = {
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }

        try:
            requests.post(
                f"{settings.SUPABASE_URL}/auth/v1/logout",
                headers=headers,
                timeout=10,
            )
        except requests.exceptions.RequestException:
            pass

    request.session.flush()

    return redirect("login")


def cadastro(request):

    if request.method == "POST":

        nome = request.POST.get("nome", "").strip()
        email = request.POST.get("email", "").strip()
        senha = request.POST.get("senha", "")

        if not nome or not email or not senha:
            messages.error(request, "Preencha todos os campos.")
            return render(request, "eventos/cadastro.html")

        if len(senha) < 8:
            messages.error(
                request,
                "A senha deve ter pelo menos 8 caracteres."
            )
            return render(request, "eventos/cadastro.html")

        headers = {
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Content-Type": "application/json",
        }

        try:
            resposta = requests.post(
                f"{settings.SUPABASE_URL}/auth/v1/signup",
                headers=headers,
                json={
                    "email": email,
                    "password": senha,
                    "data": {
                        "nome": nome
                    }
                },
                timeout=15
            )

            if resposta.status_code in [200, 201]:
                messages.success(
                    request,
                    "Cadastro realizado! Verifique seu e-mail para confirmar a conta, se solicitado."
                )
                return redirect("login")

            dados_erro = resposta.json()
            mensagem = dados_erro.get(
                "msg",
                dados_erro.get(
                    "message",
                    "Não foi possível realizar o cadastro."
                )
            )

            messages.error(request, mensagem)

        except requests.RequestException:
            messages.error(
                request,
                "Não foi possível conectar ao Supabase."
            )

    return render(request, "eventos/cadastro.html")


@exigir_papel("PARTICIPANTE", "ORGANIZADOR", "ADMINISTRADOR")
def meu_perfil(request):
    papel = request.session.get("papel")

    if papel not in ["PARTICIPANTE", "ORGANIZADOR", "ADMINISTRADOR"]:
        return redirect("login")

    acesso = verificar_acesso(request, papel)
    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_perfis = f"{settings.SUPABASE_URL}/rest/v1/perfis"
    bucket = "fotos-perfil"

    try:
        if request.method == "POST":

            nome = request.POST.get("nome", "").strip()
            email = request.POST.get("email", "").strip()
            imagem = request.FILES.get("foto")

            if not nome or not email:
                messages.error(
                    request,
                    "Preencha o nome e o e-mail."
                )
                return redirect("meu_perfil")

            dados_atualizacao = {
                "nome_completo": nome,
                "email": email,
            }

            # Envio de uma nova foto
            if imagem:

                try:
                    extensao, tipo_mime = _validar_imagem_capa(imagem)
                except ValueError as erro:
                    messages.error(request, str(erro))
                    return redirect("meu_perfil")

                nome_arquivo = f"{uuid.uuid4().hex}.{extensao}"
                caminho = f"{usuario_id}/{nome_arquivo}"

                url_storage = (
                    f"{settings.SUPABASE_URL}/storage/v1/object/"
                    f"{bucket}/{caminho}"
                )

                resposta_upload = requests.post(
                    url_storage,
                    headers={
                        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                        "Authorization": f"Bearer {access_token}",
                        "Content-Type": tipo_mime,
                    },
                    data=imagem.read(),
                    timeout=30,
                )

                if resposta_upload.status_code not in (200, 201):
                    messages.error(
                        request,
                        f"Erro ao enviar foto ({resposta_upload.status_code}): "
                        f"{resposta_upload.text[:300]}"
                    )
                    return redirect("meu_perfil")

                foto_url = (
                    f"{settings.SUPABASE_URL}/storage/v1/object/public/"
                    f"{bucket}/{quote(caminho, safe='/')}"
                )

                dados_atualizacao["foto_url"] = foto_url

            # Atualiza os dados na tabela perfis
            resposta_atualizacao = requests.patch(
                url_perfis,
                headers={
                    **headers,
                    "Prefer": "return=minimal",
                },
                params={
                    "id": f"eq.{usuario_id}",
                },
                json=dados_atualizacao,
                timeout=15,
            )

            if resposta_atualizacao.status_code in (200, 204):
                messages.success(
                    request,
                    "Perfil atualizado com sucesso!"
                )
            else:
                messages.error(
                    request,
                    f"Erro ao atualizar perfil "
                    f"({resposta_atualizacao.status_code}): "
                    f"{resposta_atualizacao.text[:300]}"
                )

            return redirect("meu_perfil")

        # Busca os dados atuais do perfil
        resposta = requests.get(
            url_perfis,
            headers=headers,
            params={
                "select": "id,nome_completo,email,foto_url",
                "id": f"eq.{usuario_id}",
            },
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar seu perfil."
            )
            perfil = {}
        else:
            dados = resposta.json()
            perfil = dados[0] if dados else {}

        if not perfil:
            messages.error(request, "Perfil não encontrado.")

    except requests.RequestException as erro:
        print("ERRO NO PERFIL:", str(erro))
        messages.error(
            request,
            "Não foi possível conectar ao Supabase."
        )
        perfil = {}

    return render(
        request,
        "eventos/perfil.html",
        {"perfil": perfil},
    )

@exigir_papel("PARTICIPANTE","ORGANIZADOR","ADMINISTRADOR")
def alterar_senha(request):

    if request.method != "POST":
        return redirect("painel")

    senha_atual = request.POST.get("senha_atual", "")
    nova_senha = request.POST.get("nova_senha", "")
    confirmar_senha = request.POST.get("confirmar_senha", "")

    if not senha_atual or not nova_senha or not confirmar_senha:
        messages.error(request, "Preencha todos os campos.")
        return redirect("configuracoes_conta")

    if nova_senha != confirmar_senha:
        messages.error(request, "As novas senhas não coincidem.")
        return redirect("configuracoes_conta")

    if senha_atual == nova_senha:
        messages.error(request, "A nova senha deve ser diferente da atual.")
        return redirect("configuracoes_conta")

    email = request.session.get("usuario_email")

    if not email:
        messages.error(request, "Não foi possível identificar sua conta. Faça login novamente.")
        return redirect("login")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Content-Type": "application/json",
    }

    try:
        # Confirma a senha atual
        resposta_login = requests.post(
            f"{settings.SUPABASE_URL}/auth/v1/token?grant_type=password",
            headers=headers,
            json={
                "email": email,
                "password": senha_atual,
            },
            timeout=15,
        )

        if resposta_login.status_code == 400:
            messages.error(request, "A senha atual está incorreta.")
            return redirect("configuracoes_conta")

        resposta_login.raise_for_status()
        dados_login = resposta_login.json()

        token = dados_login.get("access_token")

        request.session["supabase_access_token"] = token
        
        request.session["supabase_refresh_token"] = dados_login.get("refresh_token")
            
        request.session["supabase_expires_at"] = (
            time.time() + int(dados_login.get("expires_in", 3600)) - 60)

        if not token:
            messages.error(request, "Não foi possível confirmar sua identidade.")
            return redirect("configuracoes_conta")

        # Atualiza a senha no Supabase Auth
        resposta_alteracao = requests.put(
            f"{settings.SUPABASE_URL}/auth/v1/user",
            headers={
                **headers,
                "Authorization": f"Bearer {token}",
            },
            json={
                "password": nova_senha,
            },
            timeout=15,
        )

        resposta_alteracao.raise_for_status()

        messages.success(request, "Senha alterada com sucesso.")

        return redirect("configuracoes_conta")

    except requests.exceptions.RequestException:
        messages.error(
            request,
            "Não foi possível alterar a senha. Tente novamente."
        )
        return redirect("configuracoes_conta")

@exigir_papel("PARTICIPANTE","ORGANIZADOR","ADMINISTRADOR")
def configuracoes_conta(request):

    papel = request.session.get("papel")

    if papel == "PARTICIPANTE":
        return redirect("configuracoes_participante")

    if papel == "ORGANIZADOR":
        return redirect("configuracoes_organizador")

    return redirect("configuracoes_administrador")

@exigir_papel("PARTICIPANTE","ORGANIZADOR","ADMINISTRADOR")
def configuracoes_notificacoes(request):

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    url = f"{settings.SUPABASE_URL}/rest/v1/preferencias_notificacao"

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        if request.method == "POST":

            preferencias = {
                "usuario_id": usuario_id,
                "avisos_eventos": request.POST.get("avisos_eventos") == "on",
                "avisos_inscricoes": request.POST.get("avisos_inscricoes") == "on",
                "comunicados_gerais": request.POST.get("comunicados_gerais") == "on",
            }

            resposta = requests.post(
                f"{url}?on_conflict=usuario_id",
                headers={
                    **headers,
                    "Prefer": "resolution=merge-duplicates,return=minimal",
                },
                json=preferencias,
                timeout=15,
            )

            resposta.raise_for_status()

            messages.success(
                request,
                "Preferências de notificações salvas com sucesso."
            )

            return redirect("configuracoes_notificacoes")

        resposta = requests.get(
            url,
            headers=headers,
            params={
                "usuario_id": f"eq.{usuario_id}",
                "select": "*",
            },
            timeout=15,
        )

        resposta.raise_for_status()
        dados = resposta.json()

        if dados:
            preferencias = dados[0]
        else:
            preferencias = {
                "usuario_id": usuario_id,
                "avisos_eventos": True,
                "avisos_inscricoes": True,
                "comunicados_gerais": True,
            }

        return render(
            request,
            "eventos/configuracoes_notificacoes.html",
            {"preferencias": preferencias}
        )

    except requests.exceptions.RequestException:
        messages.error(
            request,
            "Não foi possível carregar ou salvar suas preferências."
        )

        return redirect("painel")

@exigir_papel("PARTICIPANTE")
def meus_eventos(request):
    papel = request.session.get("papel")

    if papel != "PARTICIPANTE":
        return redirect("painel")

    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_eventos = f"{settings.SUPABASE_URL}/rest/v1/eventos"
    url_inscricoes = f"{settings.SUPABASE_URL}/rest/v1/inscricoes"

    try:
        resposta_inscricoes = requests.get(
            url_inscricoes,
            headers=headers,
            params={
                "select": "id,evento_id,status,inscrito_em,eventos(id,titulo,local,data_inicio,data_fim,imagem_capa_url)",
                "participante_id": f"eq.{usuario_id}",
                "order": "inscrito_em.desc",
            },
            timeout=15,
        )

        if resposta_inscricoes.status_code != 200:
            messages.error(request, "Não foi possível carregar suas inscrições.")
            return redirect("painel_participante")

        inscricoes = resposta_inscricoes.json()

        ids_inscritos = {
            inscricao["evento_id"]
            for inscricao in inscricoes
            if inscricao.get("status") != "CANCELADA"
        }

        if request.method == "POST":
            evento_id = request.POST.get("evento_id", "").strip()

            if not evento_id.isdigit():
                messages.error(request, "Evento inválido.")
                return redirect("meus_eventos")

            if int(evento_id) in ids_inscritos:
                messages.warning(request, "Você já está inscrito neste evento.")
                return redirect("meus_eventos")

            resposta_evento = requests.get(
                url_eventos,
                headers=headers,
                params={
                    "select": "id",
                    "id": f"eq.{evento_id}",
                    "status": "eq.PUBLICADO",
                },
                timeout=15,
            )

            if resposta_evento.status_code != 200:
                messages.error(request, "Não foi possível verificar o evento.")
                return redirect("meus_eventos")

            if not resposta_evento.json():
                messages.error(request, "Este evento não está disponível.")
                return redirect("meus_eventos")

            resposta_cadastro = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/rpc/inscrever_evento_com_vagas",
                headers=headers,
                json={"p_evento_id": int(evento_id)},
                timeout=15,
            )

            if resposta_cadastro.status_code not in [200, 201]:
                messages.error(request, "Não foi possível realizar a inscrição.")
                return redirect("meus_eventos")

            resultado = resposta_cadastro.json()

            if resultado.get("ja_existia"):
                messages.warning(
                    request,
                    "Você já possui uma inscrição ativa neste evento."
                )
            elif resultado.get("status") == "CONFIRMADA":
                messages.success(
                    request,
                    "Inscrição realizada! Sua vaga está confirmada."
                )
            elif resultado.get("status") == "LISTA_ESPERA":
                messages.success(
                    request,
                    "Inscrição realizada! Você entrou na lista de espera."
                )
            else:
                messages.success(
                    request,
                    "Inscrição realizada com sucesso."
                )

            return redirect("meus_eventos")

        resposta_eventos = requests.get(
            url_eventos,
            headers=headers,
            params={
                "select": "id,titulo,descricao,local,data_inicio,data_fim,tipo,limite_vagas,imagem_capa_url",
                "status": "eq.PUBLICADO",
                "order": "data_inicio.asc",
            },
            timeout=15,
        )

        if resposta_eventos.status_code != 200:
            messages.error(request, "Não foi possível carregar os eventos.")
            eventos_disponiveis = []
        else:
            todos_eventos = resposta_eventos.json()

            eventos_disponiveis = [
                evento
                for evento in todos_eventos
                if evento["id"] not in ids_inscritos
            ]

        return render(
            request,
            "eventos/participante/meus_eventos.html",
            {
                "eventos_disponiveis": eventos_disponiveis,
                "inscricoes": inscricoes,
            },
        )

    except requests.RequestException:
        messages.error(request, "Erro de comunicação com o Supabase.")
        return redirect("painel_participante")

@exigir_papel("PARTICIPANTE")
def cancelar_inscricao(request):

    if request.method != "POST":
        return redirect("meus_eventos")

    inscricao_id = request.POST.get("inscricao_id", "").strip()

    if not inscricao_id.isdigit():
        messages.error(request, "Inscrição inválida.")
        return redirect("meus_eventos")

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        resposta = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/rpc/cancelar_inscricao",
            headers=headers,
            json={
                "p_inscricao_id": int(inscricao_id)
            },
            timeout=15,
        )

        if resposta.status_code not in [200, 201]:
            try:
                erro = resposta.json().get("message", "")
            except ValueError:
                erro = ""

            if "já foi cancelada" in erro:
                messages.warning(
                    request,
                    "Esta inscrição já foi cancelada."
                )

            elif "não encontrada" in erro:
                messages.error(
                    request,
                    "Inscrição não encontrada ou sem permissão."
                )

            else:
                messages.error(
                    request,
                    "Não foi possível cancelar a inscrição."
                )

            return redirect("meus_eventos")

        resultado = resposta.json()

        messages.success(
            request,
            resultado.get(
                "mensagem",
                "Inscrição cancelada com sucesso."
            )
        )

    except requests.RequestException:
        messages.error(
            request,
            "Erro de comunicação com o Supabase."
        )

    return redirect("meus_eventos")


@exigir_papel("PARTICIPANTE")
def detalhes_evento(request, evento_id):
    papel = request.session.get("papel")

    if papel != "PARTICIPANTE":
        return redirect("painel")

    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_eventos = f"{settings.SUPABASE_URL}/rest/v1/eventos"

    try:
        resposta = requests.get(
            url_eventos,
            headers=headers,
            params={
                "select": "id,titulo,descricao,local,data_inicio,data_fim,tipo,limite_vagas,imagem_capa_url,status",
                "id": f"eq.{evento_id}",
                "status": "eq.PUBLICADO",
            },
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(request, "Não foi possível carregar os detalhes do evento.")
            return redirect("meus_eventos")

        eventos_encontrados = resposta.json()

        if not eventos_encontrados:
            raise Http404("Evento não encontrado.")

        evento = eventos_encontrados[0]

        return render(
            request,
            "eventos/participante/detalhes_evento.html",
            {"evento": evento},
        )

    except requests.RequestException:
        messages.error(request, "Erro de comunicação com o Supabase.")
        return redirect("meus_eventos")

@exigir_papel("PARTICIPANTE")
def meus_certificados(request):
    papel = request.session.get("papel")

    if papel != "PARTICIPANTE":
        return redirect("painel")

    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url = f"{settings.SUPABASE_URL}/rest/v1/certificados"

    try:
        resposta = requests.get(
            url,
            headers=headers,
            params={
                "select": (
                    "id,codigo_validacao,arquivo_url,emitido_em,"
                    "revogado,inscricoes!inner("
                    "id,participante_id,evento_id,"
                    "eventos(id,titulo,data_inicio)"
                    ")"
                ),
                "inscricoes.participante_id": f"eq.{usuario_id}",
                "revogado": "eq.false",
                "order": "emitido_em.desc",
            },
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar seus certificados."
            )
            certificados = []
        else:
            certificados = resposta.json()

        return render(
            request,
            "eventos/participante/certificados.html",
            {
                "certificados": certificados,
                "total_certificados": len(certificados),
            },
        )

    except requests.RequestException:
        messages.error(
            request,
            "Erro de comunicação com o Supabase."
        )

        return render(
            request,
            "eventos/participante/certificados.html",
            {
                "certificados": [],
                "total_certificados": 0,
            },
        )


@exigir_papel("PARTICIPANTE")
def abrir_certificado(request, certificado_id):
    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        # Busca o certificado e confirma que pertence ao participante
        resposta = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={
                "select": "id,arquivo_url,revogado,inscricoes!inner(participante_id)",
                "id": f"eq.{certificado_id}",
                "inscricoes.participante_id": f"eq.{usuario_id}",
                "revogado": "eq.false",
            },
            timeout=15,
        )

        resposta.raise_for_status()
        certificados = resposta.json()

        if not certificados:
            messages.error(
                request,
                "Certificado não encontrado ou sem permissão de acesso."
            )
            return redirect("meus_certificados")

        caminho = certificados[0].get("arquivo_url")

        if not caminho:
            messages.error(
                request,
                "O arquivo deste certificado não está disponível."
            )
            return redirect("meus_certificados")

        # Gera link assinado temporário para o bucket privado
        caminho = caminho.lstrip("/")
        caminho_codificado = quote(caminho, safe="/")

        resposta_link = requests.post(
            f"{settings.SUPABASE_URL}/storage/v1/object/sign/"
            f"certificados/{caminho_codificado}",
            headers=headers,
            json={
                "expiresIn": 300
            },
            timeout=15,
        )

        resposta_link.raise_for_status()

        dados_link = resposta_link.json()
        link_assinado = dados_link.get("signedURL")

        if not link_assinado:
            messages.error(
                request,
                "Não foi possível gerar o link do certificado."
            )
            return redirect("meus_certificados")

        return redirect(_normalizar_url_assinada(link_assinado))

    except requests.RequestException:
        messages.error(
            request,
            "Não foi possível abrir o certificado. Tente novamente."
        )
        return redirect("meus_certificados")


@exigir_papel("PARTICIPANTE","ORGANIZADOR","ADMINISTRADOR")
def minhas_notificacoes(request):

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    url = f"{settings.SUPABASE_URL}/rest/v1/notificacoes"

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:

        # Marcar uma notificação como lida
        if request.method == "POST":

            # Marcar todas como lidas
            if request.POST.get("acao") == "marcar_todas":

                resposta = requests.post(
                    f"{settings.SUPABASE_URL}/rest/v1/rpc/marcar_todas_notificacoes_lidas",
                    headers=headers,
                    json={},
                    timeout=15,
                )

                resposta.raise_for_status()

                messages.success(
                    request,
                    "Todas as notificações foram marcadas como lidas."
                )

                return redirect("minhas_notificacoes")

            # Marcar uma notificação como lida
            notificacao_id = request.POST.get("notificacao_id")

            if not notificacao_id or not notificacao_id.isdigit():
                messages.error(request, "Notificação inválida.")
                return redirect("minhas_notificacoes")

            resposta = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/rpc/marcar_notificacao_lida",
                headers=headers,
                json={
                    "p_notificacao_id": int(notificacao_id)
                },
                timeout=15,
            )

            resposta.raise_for_status()

            if resposta.json() is True:
                messages.success(
                    request,
                    "Notificação marcada como lida."
                )
            else:
                messages.warning(
                    request,
                    "Notificação não encontrada."
                )

            return redirect("minhas_notificacoes")

        # Buscar notificações do usuário autenticado
        resposta = requests.get(
            url,
            headers=headers,
            params={
                "usuario_id": f"eq.{usuario_id}",
                "select": "*",
                "order": "criada_em.desc",
            },
            timeout=15,
        )

        resposta.raise_for_status()

        notificacoes = resposta.json()

        total_nao_lidas = sum(
            1 for notificacao in notificacoes
            if not notificacao["lida"]
        )

        return render(
            request,
            "eventos/notificacoes.html",
            {
                "notificacoes": notificacoes,
                "total_nao_lidas": total_nao_lidas,
            }
        )

    except requests.exceptions.RequestException:
        messages.error(
            request,
            "Não foi possível carregar as notificações."
        )
        return redirect("painel")

@exigir_papel("PARTICIPANTE")
def minhas_avaliacoes(request):
    papel = request.session.get("papel")

    if papel != "PARTICIPANTE":
        return redirect("painel")

    acesso = verificar_acesso(request, "PARTICIPANTE")
    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_inscricoes = f"{settings.SUPABASE_URL}/rest/v1/inscricoes"
    url_avaliacoes = f"{settings.SUPABASE_URL}/rest/v1/avaliacoes"

    # Enviar uma avaliação
    if request.method == "POST":
        acao = request.POST.get("acao", "enviar")

        if acao == "excluir":
            try:
                inscricao_id = int(request.POST.get("inscricao_id", ""))
            except (ValueError, TypeError):
                messages.error(request, "Inscrição inválida.")
                return redirect("minhas_avaliacoes")

            try:
                resposta_inscricao = requests.get(
                    url_inscricoes,
                    headers=headers,
                    params={
                        "select": "id",
                        "id": f"eq.{inscricao_id}",
                        "participante_id": f"eq.{usuario_id}",
                    },
                    timeout=15,
                )
                resposta_inscricao.raise_for_status()

                if not resposta_inscricao.json():
                    messages.error(
                        request,
                        "A avaliação não foi encontrada ou não pertence à sua conta.",
                    )
                    return redirect("minhas_avaliacoes")

                resposta_avaliacao = requests.get(
                    url_avaliacoes,
                    headers=headers,
                    params={
                        "select": "id",
                        "inscricao_id": f"eq.{inscricao_id}",
                    },
                    timeout=15,
                )
                resposta_avaliacao.raise_for_status()
                avaliacoes_encontradas = resposta_avaliacao.json()

                if not avaliacoes_encontradas:
                    messages.warning(request, "Avaliação não encontrada.")
                    return redirect("minhas_avaliacoes")

                avaliacao_id = avaliacoes_encontradas[0]["id"]
                resposta_exclusao = requests.delete(
                    url_avaliacoes,
                    headers={
                        **headers,
                        "Prefer": "return=minimal",
                    },
                    params={
                        "id": f"eq.{avaliacao_id}",
                        "inscricao_id": f"eq.{inscricao_id}",
                    },
                    timeout=15,
                )
                resposta_exclusao.raise_for_status()
                messages.success(request, "Avaliação excluída com sucesso.")

            except requests.RequestException:
                messages.error(
                    request,
                    "Não foi possível excluir a avaliação. Tente novamente.",
                )

            return redirect("minhas_avaliacoes")

        if acao != "enviar":
            messages.error(request, "Ação de avaliação inválida.")
            return redirect("minhas_avaliacoes")

        inscricao_id = request.POST.get("inscricao_id")
        nota = request.POST.get("nota")
        comentario = request.POST.get("comentario", "").strip()

        try:
            inscricao_id = int(inscricao_id)
            nota = int(nota)

            if nota < 1 or nota > 5:
                messages.error(request, "A nota deve estar entre 1 e 5.")
                return redirect("minhas_avaliacoes")

            # Confere se a inscrição pertence ao usuário
            resposta_inscricao = requests.get(
                url_inscricoes,
                headers=headers,
                params={
                    "select": "id,presenca_confirmada",
                    "id": f"eq.{inscricao_id}",
                    "participante_id": f"eq.{usuario_id}",
                    "presenca_confirmada": "eq.true",
                },
                timeout=15
            )

            if resposta_inscricao.status_code != 200:
                messages.error(request, "Não foi possível verificar a inscrição.")
                return redirect("minhas_avaliacoes")

            inscricoes_encontradas = resposta_inscricao.json()

            if not inscricoes_encontradas:
                messages.error(
                    request,
                    "Você só pode avaliar eventos em que sua presença foi confirmada."
                )
                return redirect("minhas_avaliacoes")

            # Verifica se já existe uma avaliação
            resposta_existente = requests.get(
                url_avaliacoes,
                headers=headers,
                params={
                    "select": "id",
                    "inscricao_id": f"eq.{inscricao_id}",
                },
                timeout=15
            )

            if resposta_existente.status_code != 200:
                messages.error(request, "Não foi possível verificar suas avaliações.")
                return redirect("minhas_avaliacoes")

            if resposta_existente.json():
                messages.warning(request, "Você já avaliou este evento.")
                return redirect("minhas_avaliacoes")

            # Salva a avaliação
            resposta = requests.post(
                url_avaliacoes,
                headers={
                    **headers,
                    "Prefer": "return=minimal",
                },
                json={
                    "inscricao_id": inscricao_id,
                    "nota": nota,
                    "comentario": comentario or None,
                },
                timeout=15
            )

            if resposta.status_code in (200, 201, 204):
                messages.success(request, "Avaliação enviada com sucesso!")
            else:
                messages.error(
                    request,
                    "Não foi possível enviar a avaliação. Verifique as permissões do banco."
                )

        except (ValueError, TypeError):
            messages.error(request, "Os dados informados são inválidos.")

        except requests.RequestException:
            messages.error(request, "Não foi possível conectar ao banco de dados.")

        return redirect("minhas_avaliacoes")

    # Busca inscrições com presença confirmada
    try:
        resposta = requests.get(
            url_inscricoes,
            headers=headers,
            params={
                "select": (
                    "id,evento_id,presenca_confirmada,"
                    "eventos(id,titulo,data_inicio,local)"
                ),
                "participante_id": f"eq.{usuario_id}",
                "presenca_confirmada": "eq.true",
                "order": "inscrito_em.desc",
            },
            timeout=15
        )

        if resposta.status_code != 200:
            messages.error(request, "Não foi possível carregar seus eventos.")
            inscricoes = []
        else:
            inscricoes = resposta.json()

            # Busca avaliações já registradas
            for inscricao in inscricoes:
                resposta_avaliacao = requests.get(
                    url_avaliacoes,
                    headers=headers,
                    params={
                        "select": "id,nota,comentario,criado_em",
                        "inscricao_id": f"eq.{inscricao['id']}",
                    },
                    timeout=15
                )

                if resposta_avaliacao.status_code == 200:
                    resultados = resposta_avaliacao.json()
                    inscricao["avaliacao"] = (
                        resultados[0] if resultados else None
                    )
                else:
                    inscricao["avaliacao"] = None

    except requests.RequestException:
        messages.error(request, "Erro ao conectar ao banco de dados.")
        inscricoes = []

    return render(
        request,
        "eventos/participante/avaliacoes.html",
        {
            "inscricoes": inscricoes,
        }
    )

@exigir_papel("PARTICIPANTE")
def galeria_eventos(request):
    papel = request.session.get("papel")

    if papel != "PARTICIPANTE":
        return redirect("painel")

    acesso = verificar_acesso(request, "PARTICIPANTE")
    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_inscricoes = f"{settings.SUPABASE_URL}/rest/v1/inscricoes"
    url_fotos = f"{settings.SUPABASE_URL}/rest/v1/fotos_evento"

    # Nome do bucket criado no Supabase Storage
    bucket = "fotos-eventos"

    try:
        # Busca os eventos nos quais o participante está inscrito
        resposta_inscricoes = requests.get(
            url_inscricoes,
            headers=headers,
            params={
                "select": "evento_id,status,eventos(id,titulo,data_inicio)",
                "participante_id": f"eq.{usuario_id}",
                "order": "inscrito_em.desc",
            },
            timeout=15
        )

        if resposta_inscricoes.status_code != 200:
            messages.error(request, "Não foi possível carregar seus eventos.")

            return render(
                request,
                "eventos/participante/galeria.html",
                {"fotos": []}
            )

        inscricoes = resposta_inscricoes.json()

        # Obtém os IDs dos eventos
        ids_eventos = list({
            inscricao["evento_id"]
            for inscricao in inscricoes
            if inscricao.get("evento_id") is not None
            and inscricao.get("status") != "CANCELADA"
        })

        fotos = []

        if ids_eventos:
            ids_formatados = ",".join(str(id) for id in ids_eventos)

            resposta_fotos = requests.get(
                url_fotos,
                headers=headers,
                params={
                    "select": (
                        "id,evento_id,caminho_arquivo,"
                        "legenda,data_foto,criada_em,"
                        "eventos(id,titulo)"
                    ),
                    "evento_id": f"in.({ids_formatados})",
                    "publicada": "eq.true",
                    "order": "criada_em.desc",
                },
                timeout=15
            )

            if resposta_fotos.status_code != 200:
                messages.error(request, "Não foi possível carregar as fotos.")
            else:
                fotos = resposta_fotos.json()

                # Monta o endereço público de cada imagem
                for foto in fotos:
                    caminho = foto["caminho_arquivo"].lstrip("/")

                    caminho_codificado = quote(caminho, safe="/")

                    foto["url_imagem"] = (
                        f"{settings.SUPABASE_URL}/storage/v1/object/public/"
                        f"{bucket}/{caminho_codificado}"
                    )

    except requests.RequestException:
        messages.error(request, "Erro ao conectar ao Supabase.")
        fotos = []

    return render(
        request,
        "eventos/participante/galeria.html",
        {
            "fotos": fotos,
            "total_fotos": len(fotos),
        }
    )

@exigir_papel("ORGANIZADOR", "ADMINISTRADOR")
def gerenciar_fotos_evento(request):
    papel = request.session.get("papel")

    if papel not in ["ORGANIZADOR", "ADMINISTRADOR"]:
        return redirect("painel")

    acesso = verificar_acesso(request, papel)
    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_eventos = f"{settings.SUPABASE_URL}/rest/v1/eventos"
    url_fotos = f"{settings.SUPABASE_URL}/rest/v1/fotos_evento"

    bucket = "fotos-eventos"

    try:
        # Busca somente os eventos do organizador conectado
        parametros_eventos = {
            "select": "id,titulo,data_inicio,status",
            "order": "criado_em.desc",
        }

        if papel == "ORGANIZADOR":
            parametros_eventos["organizador_id"] = f"eq.{usuario_id}"

        resposta_eventos = requests.get(
            url_eventos,
            headers=headers,
            params=parametros_eventos,
            timeout=15
        )

        if resposta_eventos.status_code != 200:
            messages.error(request, "Não foi possível carregar os eventos.")
            eventos = []
        else:
            eventos = resposta_eventos.json()

        # Envio ou exclusão de uma foto
        if request.method == "POST":

            acao = request.POST.get("acao", "").strip()

            # EXCLUIR FOTO
            if acao == "excluir_foto":

                foto_id = request.POST.get("foto_id", "").strip()

                if not foto_id.isdigit():
                    messages.error(request, "Foto inválida.")
                    return redirect("gerenciar_fotos_evento")

                # Localiza a foto
                resposta_busca = requests.get(
                    url_fotos,
                    headers=headers,
                    params={
                        "select": "id,evento_id,caminho_arquivo",
                        "id": f"eq.{foto_id}",
                    },
                    timeout=15
                )

                if resposta_busca.status_code != 200 or not resposta_busca.json():
                    messages.error(request, "Foto não encontrada ou sem permissão.")
                    return redirect("gerenciar_fotos_evento")

                foto = resposta_busca.json()[0]
                caminho_arquivo = foto["caminho_arquivo"]

                # Exclui o arquivo do Storage
                url_storage = (
                    f"{settings.SUPABASE_URL}/storage/v1/object/"
                    f"{bucket}/{caminho_arquivo}"
                )

                headers_storage = {
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}",
                    }
                
                resposta_storage = requests.delete(
                    url_storage,
                    headers=headers_storage,
                    timeout=20
                    )

                # Diagnóstico da autenticação no Supabase
                resposta_usuario = requests.get(
                    f"{settings.SUPABASE_URL}/auth/v1/user",
                    headers={
                        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                        "Authorization": f"Bearer {access_token}",
                    },
                    timeout=15
                    )
                
                if resposta_usuario.status_code == 200:
                    usuario_supabase = resposta_usuario.json()
                    
                    print("USUÁRIO DA SESSÃO DJANGO:", usuario_id)
                    print("USUÁRIO AUTENTICADO NO SUPABASE:", usuario_supabase.get("id"))
                    print("PAPEL DA SESSÃO:", papel)
                
                else:
                    print("ERRO AO VALIDAR TOKEN:", resposta_usuario.status_code)
                    print("RESPOSTA:", resposta_usuario.text)

                if resposta_storage.status_code not in (200, 204):
                    detalhe = resposta_storage.text[:500]

                    messages.error(
                        request,
                        f"Erro ao excluir imagem. "
                        f"HTTP {resposta_storage.status_code}: {detalhe}"
                    )
                    return redirect("gerenciar_fotos_evento")

                # Exclui o registro da tabela fotos_evento
                resposta_exclusao = requests.delete(
                    url_fotos,
                    headers={
                        **headers,
                        "Prefer": "return=minimal",
                    },
                    params={
                        "id": f"eq.{foto_id}",
                    },
                    timeout=15
                )

                if resposta_exclusao.status_code in (200, 204):
                    messages.success(request, "Foto excluída com sucesso!")
                else:
                    messages.error(
                        request,
                        "A imagem foi removida do armazenamento, "
                        "mas não foi possível excluir o registro da galeria."
                    )

                return redirect("gerenciar_fotos_evento")

            # Envio de uma nova foto
            evento_id = request.POST.get("evento_id", "").strip()
            legenda = request.POST.get("legenda", "").strip()
            data_foto = request.POST.get("data_foto") or None
            imagem = request.FILES.get("imagem")

            if not evento_id.isdigit():
                messages.error(request, "Selecione um evento válido.")
                return redirect("gerenciar_fotos_evento")

            if not imagem:
                messages.error(request, "Selecione uma imagem.")
                return redirect("gerenciar_fotos_evento")

            if imagem.size > 5 * 1024 * 1024:
                messages.error(request, "A imagem deve ter no máximo 5 MB.")
                return redirect("gerenciar_fotos_evento")

            # Confere se o evento pertence ao organizador
            parametros_validacao = {
                "select": "id",
                "id": f"eq.{evento_id}",
            }

            if papel == "ORGANIZADOR":
                parametros_validacao["organizador_id"] = f"eq.{usuario_id}"

            resposta_validacao = requests.get(
                url_eventos,
                headers=headers,
                params=parametros_validacao,
                timeout=15
            )

            if (
                resposta_validacao.status_code != 200
                or not resposta_validacao.json()
            ):
                messages.error(
                    request,
                    "Você não tem permissão para enviar fotos para esse evento."
                )
                return redirect("gerenciar_fotos_evento")

            # Valida o conteúdo real da imagem
            try:
                imagem.seek(0)

                imagem_pil = Image.open(imagem)
                formato = imagem_pil.format
                imagem_pil.verify()

                if formato not in ["JPEG", "PNG", "WEBP"]:
                    raise ValueError("Formato não permitido.")

                extensoes = {
                    "JPEG": "jpg",
                    "PNG": "png",
                    "WEBP": "webp",
                }

                extensao = extensoes[formato]

            except (UnidentifiedImageError, OSError, ValueError):
                messages.error(
                    request,
                    "Arquivo inválido. Envie uma imagem JPG, PNG ou WEBP."
                )
                return redirect("gerenciar_fotos_evento")

            imagem.seek(0)

            # Gera um nome único para o arquivo
            nome_arquivo = f"{uuid.uuid4().hex}.{extensao}"
            caminho_arquivo = f"{evento_id}/{nome_arquivo}"

            # Envia a imagem para o Supabase Storage
            url_storage = (
                f"{settings.SUPABASE_URL}/storage/v1/object/"
                f"{bucket}/{caminho_arquivo}"
            )

            resposta_upload = requests.post(
                url_storage,
                headers={
                    **headers,
                    "Content-Type": imagem.content_type or "application/octet-stream",
                },
                data=imagem.read(),
                timeout=30
            )

            if resposta_upload.status_code not in (200, 201):
                messages.error(
                    request,
                    f"Erro no Supabase Storage "
                    f"({resposta_upload.status_code}): "
                    f"{resposta_upload.text[:1000]}"
                )

                return redirect("gerenciar_fotos_evento")

            # Registra a foto na tabela
            resposta_foto = requests.post(
                url_fotos,
                headers={
                    **headers,
                    "Prefer": "return=minimal",
                },
                json={
                    "evento_id": int(evento_id),
                    "enviada_por": usuario_id,
                    "caminho_arquivo": caminho_arquivo,
                    "legenda": legenda or None,
                    "data_foto": data_foto,
                    "publicada": True,
                },
                timeout=15
            )

            if resposta_foto.status_code in (200, 201, 204):
                messages.success(request, "Foto publicada com sucesso!")
            else:
                messages.error(
                    request,
                    f"A imagem foi enviada, mas não foi registrada "
                    f"({resposta_foto.status_code}): {resposta_foto.text[:500]}"
                )

            return redirect("gerenciar_fotos_evento")

        # Busca fotos dos eventos do organizador
        fotos = []

        ids_eventos = [str(evento["id"]) for evento in eventos]

        if ids_eventos:
            resposta_fotos = requests.get(
                url_fotos,
                headers=headers,
                params={
                    "select": (
                        "id,evento_id,caminho_arquivo,legenda,"
                        "data_foto,criada_em,eventos(id,titulo)"
                    ),
                    "evento_id": f"in.({','.join(ids_eventos)})",
                    "order": "criada_em.desc",
                },
                timeout=15
            )

            if resposta_fotos.status_code == 200:
                fotos = resposta_fotos.json()

                for foto in fotos:
                    caminho = foto["caminho_arquivo"]

                    foto["url_imagem"] = (
                        f"{settings.SUPABASE_URL}/storage/v1/object/public/"
                        f"{bucket}/{caminho}"
                    )
            else:
                messages.error(
                    request,
                    f"Erro ao carregar fotos ({resposta_fotos.status_code}): "
                    f"{resposta_fotos.text[:500]}"
                )

    except requests.RequestException:
        messages.error(request, "Erro ao conectar ao Supabase.")
        eventos = []
        fotos = []

    return render(
        request,
        "eventos/organizador/gerenciar_fotos.html",
        {
            "eventos": eventos,
            "fotos": fotos,
        }
    )

@exigir_papel("ORGANIZADOR")
def gerenciar_eventos(request):
    acesso = verificar_acesso(request, "ORGANIZADOR")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url = f"{settings.SUPABASE_URL}/rest/v1/eventos"

    if request.method == "POST":
        acao = request.POST.get("acao")

        try:
            evento_id = request.POST.get("evento_id")

            # Publicar ou voltar para rascunho
            if acao in ["publicar", "rascunho"]:
                novo_status = (
                    "PUBLICADO" if acao == "publicar" else "RASCUNHO"
                )

                resposta = requests.patch(
                    url,
                    headers=headers,
                    params={
                        "id": f"eq.{evento_id}",
                        "organizador_id": f"eq.{usuario_id}",
                    },
                    json={
                        "status": novo_status,
                        "atualizado_em": timezone.now().isoformat(),
                    },
                    timeout=15
                )

                if resposta.status_code in (200, 204):
                    messages.success(
                        request,
                        "Status do evento atualizado com sucesso."
                    )
                else:
                    messages.error(
                        request,
                        "Não foi possível atualizar o evento."
                    )

            # Excluir evento
            elif acao == "excluir":
                resposta = requests.delete(
                    url,
                    headers=headers,
                    params={
                        "id": f"eq.{evento_id}",
                        "organizador_id": f"eq.{usuario_id}",
                    },
                    timeout=15
                )

                if resposta.status_code in (200, 204):
                    messages.success(
                        request,
                        "Evento excluído com sucesso."
                    )
                else:
                    messages.error(
                        request,
                        "Não foi possível excluir o evento. "
                        "Verifique se existem inscrições ou outros registros vinculados."
                    )

            # Cadastrar evento
            elif acao == "cadastrar":
                titulo = request.POST.get("titulo", "").strip()
                descricao = request.POST.get("descricao", "").strip()
                local = request.POST.get("local", "").strip()
                data_inicio = request.POST.get("data_inicio", "")
                data_fim = request.POST.get("data_fim", "")
                tipo = request.POST.get("tipo", "").strip() or "OUTRO"
                limite_vagas = request.POST.get("limite_vagas", "").strip()
                imagem_capa_url = request.POST.get(
                    "imagem_capa_url", ""
                ).strip()
                imagem_capa = request.FILES.get("imagem_capa")
                formato_capa = None

                if imagem_capa:
                    try:
                        formato_capa = _validar_imagem_capa(imagem_capa)
                    except ValueError as erro:
                        messages.error(request, str(erro))
                        return redirect("gerenciar_eventos")

                if not titulo or not local or not data_inicio:
                    messages.error(
                        request,
                        "Preencha o título, local e data de início."
                    )
                    return redirect("gerenciar_eventos")

                inicio = timezone.make_aware(
                    datetime.fromisoformat(data_inicio),
                    timezone.get_current_timezone()
                )

                fim = None

                if data_fim:
                    fim = timezone.make_aware(
                        datetime.fromisoformat(data_fim),
                        timezone.get_current_timezone()
                    )

                    if fim <= inicio:
                        messages.error(
                            request,
                            "A data de término deve ser posterior à data de início."
                        )
                        return redirect("gerenciar_eventos")

                vagas = int(limite_vagas) if limite_vagas else None

                if vagas is not None and vagas <= 0:
                    messages.error(
                        request,
                        "O limite de vagas deve ser maior que zero."
                    )
                    return redirect("gerenciar_eventos")

                dados_evento = {
                    "titulo": titulo,
                    "descricao": descricao or None,
                    "local": local,
                    "data_inicio": inicio.isoformat(),
                    "data_fim": fim.isoformat() if fim else None,
                    "tipo": tipo,
                    "limite_vagas": vagas,
                    "imagem_capa_url": (
                        None if imagem_capa else imagem_capa_url or None
                    ),
                    "status": "RASCUNHO",
                    "organizador_id": usuario_id,
                }

                resposta = requests.post(
                    url,
                    headers={
                        **headers,
                        "Prefer": (
                            "return=representation"
                            if imagem_capa
                            else "return=minimal"
                        ),
                    },
                    json=dados_evento,
                    timeout=15
                )

                if resposta.status_code in (200, 201, 204):
                    if imagem_capa:
                        caminho_capa = None
                        try:
                            evento_criado = resposta.json()[0]
                            caminho_capa, url_capa = _upload_imagem_capa(
                                imagem_capa,
                                evento_criado["id"],
                                access_token,
                                *formato_capa,
                            )
                            resposta_capa = requests.patch(
                                url,
                                headers=headers,
                                params={
                                    "id": f"eq.{evento_criado['id']}",
                                    "organizador_id": f"eq.{usuario_id}",
                                },
                                json={"imagem_capa_url": url_capa},
                                timeout=15,
                            )

                            if resposta_capa.status_code in (200, 204):
                                messages.success(
                                    request,
                                    "Evento cadastrado com imagem de capa.",
                                )
                            else:
                                _limpar_imagem_capa(
                                    request,
                                    caminho_capa,
                                    access_token,
                                )
                                messages.error(
                                    request,
                                    "O evento foi cadastrado, mas não foi "
                                    "possível salvar a imagem de capa.",
                                )
                        except (
                            requests.RequestException,
                            ValueError,
                            KeyError,
                            IndexError,
                            TypeError,
                        ):
                            _limpar_imagem_capa(
                                request,
                                caminho_capa,
                                access_token,
                            )
                            messages.warning(
                                request,
                                "O evento foi cadastrado, mas não foi "
                                "possível enviar a imagem de capa.",
                            )
                    else:
                        messages.success(
                            request,
                            "Evento cadastrado como rascunho com sucesso!"
                        )
                else:
                    messages.error(
                        request,
                        "Não foi possível cadastrar o evento. "
                        "Verifique as permissões do Supabase."
                    )

            else:
                messages.error(request, "Ação inválida.")

        except (ValueError, TypeError):
            messages.error(
                request,
                "Confira os valores informados, especialmente datas e vagas."
            )

        except requests.RequestException:
            messages.error(
                request,
                "Não foi possível conectar ao Supabase."
            )

        return redirect("gerenciar_eventos")

    # Listar eventos do organizador
    try:
        resposta = requests.get(
            url,
            headers=headers,
            params={
                "select": (
                    "id,titulo,descricao,local,data_inicio,"
                    "data_fim,tipo,limite_vagas,status,"
                    "imagem_capa_url,criado_em"
                ),
                "organizador_id": f"eq.{usuario_id}",
                "order": "criado_em.desc",
            },
            timeout=15
        )

        if resposta.status_code == 200:
            eventos = resposta.json()
        else:
            eventos = []
            messages.error(
                request,
                "Não foi possível carregar seus eventos."
            )

    except requests.RequestException:
        eventos = []
        messages.error(
            request,
            "Erro ao conectar ao Supabase."
        )

    return render(
        request,
        "eventos/organizador/gerenciar_eventos.html",
        {
            "eventos": eventos,
            "total_eventos": len(eventos),
        }
    )

@exigir_papel("ORGANIZADOR")
def editar_evento(request, evento_id):
    acesso = verificar_acesso(request, "ORGANIZADOR")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url = f"{settings.SUPABASE_URL}/rest/v1/eventos"

    parametros = {
        "select": "*",
        "id": f"eq.{evento_id}",
        "organizador_id": f"eq.{usuario_id}",
    }

    try:
        if request.method == "POST":
            titulo = request.POST.get("titulo", "").strip()
            descricao = request.POST.get("descricao", "").strip()
            local = request.POST.get("local", "").strip()
            data_inicio = request.POST.get("data_inicio", "")
            data_fim = request.POST.get("data_fim", "")
            tipo = request.POST.get("tipo", "").strip() or "OUTRO"
            limite_vagas = request.POST.get("limite_vagas", "").strip()
            imagem_capa_url = request.POST.get(
                "imagem_capa_url", ""
            ).strip()
            imagem_capa = request.FILES.get("imagem_capa")
            formato_capa = None

            if not titulo or not local or not data_inicio:
                messages.error(
                    request,
                    "Preencha o título, local e data de início."
                )
                return redirect("editar_evento", evento_id=evento_id)

            if imagem_capa:
                try:
                    formato_capa = _validar_imagem_capa(imagem_capa)
                except ValueError as erro:
                    messages.error(request, str(erro))
                    return redirect("editar_evento", evento_id=evento_id)

            inicio = timezone.make_aware(
                datetime.fromisoformat(data_inicio),
                timezone.get_current_timezone()
            )

            fim = None

            if data_fim:
                fim = timezone.make_aware(
                    datetime.fromisoformat(data_fim),
                    timezone.get_current_timezone()
                )

                if fim <= inicio:
                    messages.error(
                        request,
                        "A data de término deve ser posterior à data de início."
                    )
                    return redirect("editar_evento", evento_id=evento_id)

            vagas = int(limite_vagas) if limite_vagas else None

            if vagas is not None and vagas <= 0:
                messages.error(
                    request,
                    "O limite de vagas deve ser maior que zero."
                )
                return redirect("editar_evento", evento_id=evento_id)

            caminho_capa = None
            if imagem_capa:
                caminho_capa, imagem_capa_url = _upload_imagem_capa(
                    imagem_capa,
                    evento_id,
                    access_token,
                    *formato_capa,
                )

            dados = {
                "titulo": titulo,
                "descricao": descricao or None,
                "local": local,
                "data_inicio": inicio.isoformat(),
                "data_fim": fim.isoformat() if fim else None,
                "tipo": tipo,
                "limite_vagas": vagas,
                "imagem_capa_url": imagem_capa_url or None,
                "atualizado_em": timezone.now().isoformat(),
            }

            try:
                resposta = requests.patch(
                    url,
                    headers=headers,
                    params={
                        "id": f"eq.{evento_id}",
                        "organizador_id": f"eq.{usuario_id}",
                    },
                    json=dados,
                    timeout=15
                )
            except requests.RequestException:
                _limpar_imagem_capa(request, caminho_capa, access_token)
                raise

            if resposta.status_code in (200, 204):
                messages.success(
                    request,
                    "Evento atualizado com sucesso!"
                )
                return redirect("gerenciar_eventos")

            _limpar_imagem_capa(request, caminho_capa, access_token)
            messages.error(
                request,
                "Não foi possível atualizar o evento."
            )

        resposta = requests.get(
            url,
            headers=headers,
            params=parametros,
            timeout=15
        )

        if resposta.status_code != 200 or not resposta.json():
            raise Http404("Evento não encontrado.")

        evento = resposta.json()[0]        
        evento["data_inicio_form"] = timezone.localtime(
            datetime.fromisoformat(
                str(evento["data_inicio"])
                )
        ).strftime("%Y-%m-%dT%H:%M")
        
        evento["data_fim_form"] = ""
        
        if evento.get("data_fim"):
            evento["data_fim_form"] = timezone.localtime(
                datetime.fromisoformat(
                    str(evento["data_fim"])
                )
            ).strftime("%Y-%m-%dT%H:%M")

        return render(
            request,
            "eventos/organizador/editar_evento.html",
            {
                "evento": evento,
            }
        )

    except (ValueError, TypeError):
        messages.error(request, "Confira os dados informados.")
        return redirect("editar_evento", evento_id=evento_id)

    except requests.RequestException:
        messages.error(request, "Erro ao conectar ao Supabase.")
        return redirect("gerenciar_eventos")

def _anexar_fotos_participantes(request, headers, inscricoes):
    ids_participantes = set()
    emails_participantes = set()

    for inscricao in inscricoes:
        inscricao["participante_foto_url"] = None
        participante_id = inscricao.get("participante_id")
        try:
            ids_participantes.add(str(uuid.UUID(str(participante_id))))
        except (ValueError, TypeError, AttributeError):
            pass

        email = inscricao.get("participante_email")
        if email:
            emails_participantes.add(str(email).strip())

    if not ids_participantes and not emails_participantes:
        if inscricoes:
            messages.error(
                request,
                "As inscrições não incluem dados para localizar as fotos "
                "dos participantes."
            )
        return

    if emails_participantes:
        emails_formatados = ",".join(
            '"'
            + email.replace("\\", "\\\\").replace('"', '\\"')
            + '"'
            for email in sorted(emails_participantes)
        )
        parametros = {
            "select": "id,email,foto_url",
            "email": f"in.({emails_formatados})",
        }
    else:
        parametros = {
            "select": "id,foto_url",
            "id": f"in.({','.join(sorted(ids_participantes))})",
        }

    try:
        resposta = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/perfis",
            headers=headers,
            params=parametros,
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar as fotos dos participantes."
            )
            return

        perfis = resposta.json()
        if not isinstance(perfis, list):
            messages.error(
                request,
                "A resposta dos perfis dos participantes é inválida."
            )
            return

        fotos_por_email = {
            str(perfil["email"]).strip().casefold(): perfil.get("foto_url")
            for perfil in perfis
            if perfil.get("email")
        }
        fotos_por_id = {
            str(perfil["id"]): perfil.get("foto_url")
            for perfil in perfis
            if perfil.get("id")
        }

        for inscricao in inscricoes:
            email = str(
                inscricao.get("participante_email") or ""
            ).strip().casefold()
            if email in fotos_por_email:
                inscricao["participante_foto_url"] = fotos_por_email[email]
                continue

            participante_id = inscricao.get("participante_id")
            try:
                participante_id = str(uuid.UUID(str(participante_id)))
            except (ValueError, TypeError, AttributeError):
                continue
            if participante_id in fotos_por_id:
                inscricao["participante_foto_url"] = fotos_por_id[
                    participante_id
                ]

    except requests.RequestException:
        messages.error(
            request,
            "Não foi possível conectar ao Supabase para carregar as fotos."
        )


@exigir_papel("ORGANIZADOR")
def gerenciar_inscricoes(request):
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_rpc = f"{settings.SUPABASE_URL}/rest/v1/rpc/"

    if request.method == "POST":
        try:
            inscricao_id = int(request.POST.get("inscricao_id", ""))
            valor_presenca = request.POST.get("presenca")

            if valor_presenca not in ["true", "false"]:
                messages.error(request, "Ação de presença inválida.")
                return redirect("gerenciar_inscricoes")

            resposta = requests.post(
                url_rpc + "confirmar_presenca_inscricao",
                headers=headers,
                json={
                    "p_inscricao_id": inscricao_id,
                    "p_presenca": valor_presenca == "true",
                },
                timeout=15,
            )

            resposta.raise_for_status()

            if valor_presenca == "true":
                messages.success(request, "Presença confirmada com sucesso.")
            else:
                messages.success(request, "Confirmação de presença desfeita.")

            return redirect("gerenciar_inscricoes")

        except ValueError:
            messages.error(request, "Identificador de inscrição inválido.")
            return redirect("gerenciar_inscricoes")

        except requests.exceptions.RequestException:
            messages.error(
                request,
                "Não foi possível atualizar a presença."
            )
            return redirect("gerenciar_inscricoes")

    try:
        resposta = requests.post(
            url_rpc + "listar_inscricoes_organizador",
            headers=headers,
            json={},
            timeout=15,
        )

        resposta.raise_for_status()
        inscricoes = resposta.json()
        _anexar_fotos_participantes(request, headers, inscricoes)

        for inscricao in inscricoes:
            inscricao["inscrito_em_formatado"] = "Data não disponível"

            if inscricao.get("inscrito_em"):
                try:
                    data = datetime.fromisoformat(
                        str(inscricao["inscrito_em"])
                    )

                    inscricao["inscrito_em_formatado"] = timezone.localtime(
                        data
                    ).strftime("%d/%m/%Y às %H:%M")

                except (ValueError, TypeError):
                    pass

    except requests.exceptions.RequestException:
        inscricoes = []
        messages.error(
            request,
            "Não foi possível carregar as inscrições."
        )

    return render(
        request,
        "eventos/organizador/inscricoes.html",
        {
            "inscricoes": inscricoes,
            "total_inscricoes": len(inscricoes),
        },
    )


@exigir_papel("ORGANIZADOR")
def avaliacoes_eventos(request):
    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")
    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        resposta = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": (
                    "id,titulo,"
                    "inscricoes(id,avaliacoes(id,nota,comentario,criado_em))"
                ),
                "organizador_id": f"eq.{usuario_id}",
                "order": "criado_em.desc",
            },
            timeout=15,
        )
        resposta.raise_for_status()
        eventos = resposta.json()

        for evento in eventos:
            avaliacoes = []
            inscricoes = evento.get("inscricoes") or []
            if isinstance(inscricoes, dict):
                inscricoes = [inscricoes]

            for inscricao in inscricoes:
                avaliacoes_inscricao = (
                    inscricao.get("avaliacoes")
                    or inscricao.get("avaliacao")
                    or []
                )
                if isinstance(avaliacoes_inscricao, dict):
                    avaliacoes_inscricao = [avaliacoes_inscricao]
                avaliacoes.extend(avaliacoes_inscricao)

            evento["avaliacoes"] = avaliacoes
            evento["total_avaliacoes"] = len(avaliacoes)
            evento["media_notas"] = (
                round(
                    sum(float(avaliacao["nota"]) for avaliacao in avaliacoes)
                    / len(avaliacoes),
                    1,
                )
                if avaliacoes
                else None
            )

    except requests.RequestException:
        eventos = []
        messages.error(request, "Não foi possível carregar as avaliações.")

    return render(
        request,
        "eventos/organizador/avaliacoes.html",
        {"eventos": eventos},
    )


@exigir_papel("ORGANIZADOR")
def gerenciar_certificados_evento(request):
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    url_rpc = f"{settings.SUPABASE_URL}/rest/v1/rpc/"
    url_rest = f"{settings.SUPABASE_URL}/rest/v1/"

    # Ações de emissão e revogação
    if request.method == "POST":
        acao = request.POST.get("acao")

        try:
            inscricao_id = int(request.POST.get("inscricao_id", "0"))
            certificado_id = int(request.POST.get("certificado_id", "0"))

            if acao == "revogar":
                motivo = request.POST.get("motivo", "").strip()

                resposta = requests.post(
                    url_rpc + "revogar_certificado_organizador",
                    headers=headers,
                    json={
                        "p_certificado_id": certificado_id,
                        "p_motivo": motivo,
                    },
                    timeout=20,
                )
                resposta.raise_for_status()

                messages.success(request, "Certificado revogado com sucesso.")
                return redirect("gerenciar_certificados_evento")

            elif acao == "emitir":
                # Consultar inscrições elegíveis do organizador
                resposta = requests.post(
                    url_rpc + "listar_certificados_organizador",
                    headers=headers,
                    json={},
                    timeout=20,
                )
                resposta.raise_for_status()

                inscricoes = resposta.json()

                inscricao = next(
                    (
                        item for item in inscricoes
                        if item["inscricao_id"] == inscricao_id
                    ),
                    None,
                )

                if not inscricao:
                    messages.error(
                        request,
                        "Inscrição não encontrada ou sem presença confirmada."
                    )
                    return redirect("gerenciar_certificados_evento")

                if inscricao.get("certificado_id"):
                    messages.error(
                        request,
                        "Esta inscrição já possui um certificado cadastrado."
                    )
                    return redirect("gerenciar_certificados_evento")

                codigo = str(uuid.uuid4())
                nome_arquivo = f"{uuid.uuid4()}.pdf"
                caminho = f"{inscricao['evento_id']}/{nome_arquivo}"

                # Gerar o PDF em memória
                arquivo_pdf = io.BytesIO()

                documento = SimpleDocTemplate(
                    arquivo_pdf,
                    pagesize=A4,
                    rightMargin=60,
                    leftMargin=60,
                    topMargin=80,
                    bottomMargin=60,
                )

                estilos = getSampleStyleSheet()

                titulo = ParagraphStyle(
                    "TituloCertificado",
                    parent=estilos["Title"],
                    alignment=TA_CENTER,
                    fontSize=25,
                    leading=32,
                    spaceAfter=35,
                )

                texto_centralizado = ParagraphStyle(
                    "TextoCertificado",
                    parent=estilos["Normal"],
                    alignment=TA_CENTER,
                    fontSize=14,
                    leading=24,
                )

                from xml.sax.saxutils import escape

                nome = escape(
                    str(inscricao.get("participante_nome") or "Participante")
                )
                evento = escape(
                    str(inscricao.get("evento_titulo") or "Evento acadêmico")
                )

                conteudo = [
                    Spacer(1, 70),
                    Paragraph("CERTIFICADO", titulo),
                    Paragraph(
                        "Certificamos que",
                        texto_centralizado
                    ),
                    Spacer(1, 20),
                    Paragraph(
                        f"<b>{nome}</b>",
                        texto_centralizado
                    ),
                    Spacer(1, 20),
                    Paragraph(
                        f"participou do evento <b>{evento}</b>, "
                        "com presença confirmada pela organização.",
                        texto_centralizado
                    ),
                    Spacer(1, 45),
                    Paragraph(
                        f"Código de validação: {codigo}",
                        texto_centralizado
                    ),
                ]

                documento.build(conteudo)
                arquivo_pdf.seek(0)

                # Enviar PDF para o Storage privado
                headers_storage = {
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/pdf",
                    "x-upsert": "false",
                }

                upload = requests.post(
                    f"{settings.SUPABASE_URL}/storage/v1/object/"
                    f"certificados/{caminho}",
                    headers=headers_storage,
                    data=arquivo_pdf.getvalue(),
                    timeout=30,
                )
                upload.raise_for_status()

                # Registrar certificado no banco
                try:
                    resposta = requests.post(
                        url_rest + "certificados",
                        headers={
                            **headers,
                            "Prefer": "return=representation",
                        },
                        json={
                            "inscricao_id": inscricao_id,
                            "codigo_validacao": codigo,
                            "arquivo_url": caminho,
                            "revogado": False,
                        },
                        timeout=20,
                    )
                    resposta.raise_for_status()

                except requests.exceptions.RequestException:
                    # Remover o arquivo se não conseguir registrar no banco
                    requests.delete(
                        f"{settings.SUPABASE_URL}/storage/v1/object/"
                        f"certificados/{caminho}",
                        headers=headers_storage,
                        timeout=20,
                    )
                    raise

                messages.success(
                    request,
                    "Certificado gerado e registrado com sucesso."
                )
                return redirect("gerenciar_certificados_evento")

            else:
                messages.error(request, "Ação inválida.")
                return redirect("gerenciar_certificados_evento")

        except ValueError:
            messages.error(request, "Identificador inválido.")
            return redirect("gerenciar_certificados_evento")

        except requests.exceptions.RequestException:
            messages.error(
                request,
                "Não foi possível concluir a operação no Supabase. "
                "Verifique as permissões e tente novamente."
            )
            return redirect("gerenciar_certificados_evento")

    # Carregar inscrições elegíveis e certificados existentes
    try:
        resposta = requests.post(
            url_rpc + "listar_certificados_organizador",
            headers=headers,
            json={},
            timeout=20,
        )
        resposta.raise_for_status()

        inscricoes = resposta.json()
        _anexar_fotos_participantes(request, headers, inscricoes)

        # Gerar links temporários para os PDFs existentes
        for inscricao in inscricoes:
            inscricao["link_certificado"] = None

            caminho = inscricao.get("arquivo_url")

            if caminho and inscricao.get("certificado_id"):
                assinatura = requests.post(
                    f"{settings.SUPABASE_URL}/storage/v1/object/"
                    f"sign/certificados/{caminho}",
                    headers=headers,
                    json={"expiresIn": 3600},
                    timeout=20,
                )

                if assinatura.ok:
                    dados = assinatura.json()
                    link = dados.get("signedURL")

                    if link:
                        inscricao["link_certificado"] = (
                            _normalizar_url_assinada(link)
                        )

    except requests.exceptions.RequestException:
        inscricoes = []
        messages.error(
            request,
            "Não foi possível carregar os certificados."
        )

    return render(
        request,
        "eventos/organizador/certificados.html",
        {
            "inscricoes": inscricoes,
        },
    )

def validar_certificado(request):
    resultado = None
    codigo = ""

    if request.method == "GET":
        codigo = request.GET.get("codigo", "").strip()

        if codigo:
            try:
                # Verificar formato do UUID
                codigo = str(uuid.UUID(codigo))

                headers = {
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Content-Type": "application/json",
                }

                resposta = requests.post(
                    f"{settings.SUPABASE_URL}/rest/v1/rpc/validar_certificado",
                    headers=headers,
                    json={"p_codigo": codigo},
                    timeout=15,
                )

                resposta.raise_for_status()
                dados = resposta.json()

                if dados:
                    resultado = dados[0]

                    if resultado.get("emitido_em"):
                        data = datetime.fromisoformat(
                            str(resultado["emitido_em"])
                        )
                        resultado["emitido_em_formatado"] = (
                            timezone.localtime(data).strftime("%d/%m/%Y")
                        )

            except ValueError:
                resultado = {
                    "valido": False,
                    "mensagem": "O código informado não possui um formato válido.",
                }

            except requests.exceptions.RequestException:
                resultado = {
                    "valido": False,
                    "mensagem": "Não foi possível consultar o certificado. Tente novamente.",
                }

    return render(
        request,
        "eventos/validar_certificado.html",
        {
            "codigo": codigo,
            "resultado": resultado,
        },
    )

@exigir_papel("ADMINISTRADOR")
def gerenciar_eventos_administrador(request):
    acesso = verificar_acesso(request, "ADMINISTRADOR")

    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    if request.method == "POST":
        evento_id = request.POST.get("evento_id")
        novo_status = request.POST.get("status")

        if not evento_id:
            messages.error(request, "Evento inválido.")
            return redirect("gerenciar_eventos_administrador")

        if novo_status not in ["RASCUNHO", "PUBLICADO"]:
            messages.error(request, "Status inválido.")
            return redirect("gerenciar_eventos_administrador")

        try:
            resposta = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/rpc/moderar_evento_administrador",
                headers=headers,
                json={
                    "p_evento_id": evento_id,
                    "p_novo_status": novo_status,
                },
                timeout=15,
            )
            resposta.raise_for_status()

            messages.success(request, "Status do evento atualizado.")

        except requests.exceptions.RequestException:
            messages.error(
                request,
                "Não foi possível atualizar o evento. Verifique sua conexão e tente novamente."
            )

        return redirect("gerenciar_eventos_administrador")

    eventos = []

    try:
        resposta = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/rpc/listar_eventos_administrador",
            headers=headers,
            json={},
            timeout=15,
        )
        resposta.raise_for_status()
        eventos = resposta.json()

    except requests.exceptions.RequestException:
        messages.error(request, "Não foi possível carregar os eventos.")

    return render(
        request,
        "eventos/administrador/eventos.html",
        {"eventos": eventos},
    )

@exigir_papel("ADMINISTRADOR")
def configuracoes_administrador(request):
    acesso = verificar_acesso(request, "ADMINISTRADOR")

    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    total_usuarios = 0
    total_eventos = 0
    total_participantes = 0
    total_organizadores = 0
    total_administradores = 0
    total_publicados = 0
    total_rascunhos = 0

    try:
        resposta_usuarios = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/rpc/listar_usuarios_administrador",
            headers=headers,
            json={},
            timeout=15,
        )
        resposta_usuarios.raise_for_status()
        usuarios = resposta_usuarios.json()

        total_usuarios = len(usuarios)

        for usuario in usuarios:
            papel = usuario.get("papel")

            if papel == "PARTICIPANTE":
                total_participantes += 1
            elif papel == "ORGANIZADOR":
                total_organizadores += 1
            elif papel == "ADMINISTRADOR":
                total_administradores += 1

        resposta_eventos = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/rpc/listar_eventos_administrador",
            headers=headers,
            json={},
            timeout=15,
        )
        resposta_eventos.raise_for_status()
        eventos = resposta_eventos.json()

        total_eventos = len(eventos)

        for evento in eventos:
            if evento.get("status") == "PUBLICADO":
                total_publicados += 1
            elif evento.get("status") == "RASCUNHO":
                total_rascunhos += 1

    except requests.exceptions.RequestException:
        messages.error(
            request,
            "Não foi possível carregar todas as informações da plataforma."
        )

    contexto = {
        "total_usuarios": total_usuarios,
        "total_eventos": total_eventos,
        "total_participantes": total_participantes,
        "total_organizadores": total_organizadores,
        "total_administradores": total_administradores,
        "total_publicados": total_publicados,
        "total_rascunhos": total_rascunhos,
    }

    return render(
        request,
        "eventos/administrador/configuracoes.html",
        contexto,
    )