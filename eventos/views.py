import uuid
from datetime import datetime
import requests

from django.conf import settings
from django.contrib import messages
from django.shortcuts import render, redirect
from django.http import HttpResponse, FileResponse, Http404
from django.utils import timezone
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont


def converter_data_supabase(valor):
    """Converte timestamps ISO do Supabase em datetime para os templates."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor
    try:
        return datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None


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
            request.session["supabase_refresh_token"] = dados.get(
                "refresh_token"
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


def painel_participante(request):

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

        for inscricao in inscricoes:
            evento = inscricao.get("eventos")
            if isinstance(evento, dict):
                for campo in ("data_inicio", "data_fim"):
                    evento[campo] = converter_data_supabase(evento.get(campo))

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


def painel_organizador(request):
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

        total_certificados = 0
        all_inscricao_ids = [
            str(insc["id"])
            for evento in eventos
            for insc in (evento.get("inscricoes") or [])
            if insc.get("id")
        ]
        if all_inscricao_ids:
            try:
                resp_cert_count = requests.get(
                    f"{settings.SUPABASE_URL}/rest/v1/certificados",
                    headers=headers,
                    params={
                        "select": "id",
                        "inscricao_id": f"in.({','.join(all_inscricao_ids)})",
                        "revogado": "eq.false",
                    },
                    timeout=15,
                )
                if resp_cert_count.status_code == 200:
                    total_certificados = len(resp_cert_count.json())
            except requests.RequestException:
                pass

        total_fotos = 0
        if eventos:
            try:
                ids_eventos = [str(e["id"]) for e in eventos if e.get("id")]
                if ids_eventos:
                    resp_fotos_count = requests.get(
                        f"{settings.SUPABASE_URL}/rest/v1/fotos_evento",
                        headers=headers,
                        params={
                            "select": "id",
                            "evento_id": f"in.({','.join(ids_eventos)})",
                        },
                        timeout=15,
                    )
                    if resp_fotos_count.status_code == 200:
                        total_fotos = len(resp_fotos_count.json())
            except requests.RequestException:
                pass

        # Contagem de avaliações e média
        total_avaliacoes = 0
        media_avaliacoes = 0
        if eventos:
            try:
                ids_ev = [str(e["id"]) for e in eventos if e.get("id")]
                if ids_ev:
                    resp_aval_count = requests.get(
                        f"{settings.SUPABASE_URL}/rest/v1/avaliacoes",
                        headers=headers,
                        params={
                            "select": "id,nota",
                            "evento_id": f"in.({','.join(ids_ev)})",
                        },
                        timeout=15,
                    )
                    if resp_aval_count.status_code == 200:
                        avals = resp_aval_count.json()
                        total_avaliacoes = len(avals)
                        if total_avaliacoes > 0:
                            soma = sum(
                                a.get("nota", 0) for a in avals
                            )
                            media_avaliacoes = round(
                                soma / total_avaliacoes, 1
                            )
            except requests.RequestException:
                pass

        contexto = {
            "eventos": eventos,
            "total_eventos": total_eventos,
            "total_publicados": total_publicados,
            "total_inscricoes": total_inscricoes,
            "total_participacoes": total_participacoes,
            "total_certificados": total_certificados,
            "total_fotos": total_fotos,
            "total_avaliacoes": total_avaliacoes,
            "media_avaliacoes": media_avaliacoes,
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


def upload_arquivo_supabase(arquivo, bucket, caminho_arquivo, access_token):
    """
    Realiza o envio de um arquivo para o Supabase Storage
    e retorna sua URL pública caso o upload tenha sucesso.
    """
    try:
        url = f"{settings.SUPABASE_URL}/storage/v1/object/{bucket}/{caminho_arquivo}"
        headers = {
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": getattr(arquivo, "content_type", "application/octet-stream"),
        }
        arquivo.seek(0)
        resposta = requests.post(
            url,
            headers=headers,
            data=arquivo.read(),
            timeout=30,
        )
        if resposta.status_code in [200, 201]:
            return f"{settings.SUPABASE_URL}/storage/v1/object/public/{bucket}/{caminho_arquivo}"
        return None
    except requests.RequestException:
        return None


def gerenciar_eventos(request):
    """
    Lista todos os eventos cadastrados pelo organizador logado.
    """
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
                "select": "id,titulo,descricao,local,data_inicio,data_fim,status,limite_vagas,imagem_capa_url,criado_em,inscricoes(id,status,presenca_confirmada)",
                "organizador_id": f"eq.{usuario_id}",
                "order": "criado_em.desc",
            },
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(request, "Não foi possível carregar a lista de eventos.")
            eventos = []
        else:
            eventos = resposta.json()

        return render(
            request,
            "eventos/organizador/eventos.html",
            {"eventos": eventos},
        )

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")
        return render(
            request,
            "eventos/organizador/eventos.html",
            {"eventos": []},
        )


def criar_evento(request):
    """
    Permite ao organizador cadastrar um novo evento como rascunho ou publicado.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    if request.method == "POST":
        titulo = request.POST.get("titulo", "").strip()
        descricao = request.POST.get("descricao", "").strip()
        local = request.POST.get("local", "").strip()
        data_inicio_str = request.POST.get("data_inicio", "").strip()
        data_fim_str = request.POST.get("data_fim", "").strip()
        limite_vagas_str = request.POST.get("limite_vagas", "").strip()
        acao = request.POST.get("acao", "rascunho")

        evento_form = {
            "titulo": titulo,
            "descricao": descricao,
            "local": local,
            "data_inicio_input": data_inicio_str,
            "data_fim_input": data_fim_str,
            "limite_vagas": limite_vagas_str,
        }

        if not titulo or not data_inicio_str or not data_fim_str:
            messages.error(request, "Preencha os campos obrigatórios: Título, Data de início e Data de término.")
            return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})

        try:
            dt_inicio = datetime.fromisoformat(data_inicio_str)
            dt_fim = datetime.fromisoformat(data_fim_str)
            if dt_fim <= dt_inicio:
                messages.error(request, "A data de término deve ser posterior à data de início.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})
        except ValueError:
            messages.error(request, "Formato de data e hora inválido.")
            return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})

        limite_vagas = None
        if limite_vagas_str:
            try:
                limite_vagas = int(limite_vagas_str)
                if limite_vagas <= 0:
                    messages.error(request, "O limite de vagas deve ser um número maior que zero.")
                    return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})
            except ValueError:
                messages.error(request, "O limite de vagas deve ser um número inteiro válido.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})

        imagem_capa_url = None
        if "imagem_capa" in request.FILES:
            arquivo = request.FILES["imagem_capa"]
            ext = arquivo.name.split(".")[-1].lower()
            if ext not in ["jpg", "jpeg", "png", "webp"]:
                messages.error(request, "Formato de imagem inválido. Utilize JPG, PNG ou WEBP.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})
            if arquivo.size > 5 * 1024 * 1024:
                messages.error(request, "A imagem de capa deve ter no máximo 5 MB.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})

            caminho_arquivo = f"capas/{usuario_id}_{uuid.uuid4().hex[:8]}.{ext}"
            imagem_capa_url = upload_arquivo_supabase(arquivo, "eventos", caminho_arquivo, access_token)
            if not imagem_capa_url:
                messages.warning(request, "Não foi possível enviar a imagem de capa. O evento será cadastrado sem imagem.")

        status = "PUBLICADO" if acao == "publicar" else "RASCUNHO"

        payload = {
            "organizador_id": usuario_id,
            "titulo": titulo,
            "descricao": descricao,
            "local": local,
            "data_inicio": dt_inicio.isoformat(),
            "data_fim": dt_fim.isoformat(),
            "limite_vagas": limite_vagas,
            "status": status,
            "imagem_capa_url": imagem_capa_url,
        }

        try:
            resposta = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/eventos",
                headers={
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                    "Prefer": "return=representation",
                },
                json=payload,
                timeout=15,
            )

            if resposta.status_code in [200, 201]:
                status_label = "publicado" if status == "PUBLICADO" else "salvo como rascunho"
                messages.success(request, f"Evento '{titulo}' {status_label} com sucesso!")
                return redirect("gerenciar_eventos")
            else:
                messages.error(request, "Não foi possível cadastrar o evento no Supabase.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})

        except requests.RequestException:
            messages.error(request, "Erro ao conectar com o Supabase.")
            return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": evento_form})

    return render(request, "eventos/organizador/form_evento.html", {"modo": "criar", "evento": {}})


def editar_evento(request, evento_id):
    """
    Permite ao organizador editar as informações de seu próprio evento.
    Garante que o evento pertença ao organizador logado.
    """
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
                "id": f"eq.{evento_id}",
                "organizador_id": f"eq.{usuario_id}",
                "select": "*",
            },
            timeout=15,
        )

        if resposta.status_code != 200:
            messages.error(request, "Erro ao buscar os dados do evento.")
            return redirect("gerenciar_eventos")

        dados = resposta.json()
        if not dados:
            messages.error(request, "Evento não encontrado ou você não tem permissão para alterá-lo.")
            return redirect("gerenciar_eventos")

        evento = dados[0]

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")
        return redirect("gerenciar_eventos")

    if request.method == "POST":
        titulo = request.POST.get("titulo", "").strip()
        descricao = request.POST.get("descricao", "").strip()
        local = request.POST.get("local", "").strip()
        data_inicio_str = request.POST.get("data_inicio", "").strip()
        data_fim_str = request.POST.get("data_fim", "").strip()
        limite_vagas_str = request.POST.get("limite_vagas", "").strip()
        acao = request.POST.get("acao", "")

        if not titulo or not data_inicio_str or not data_fim_str:
            messages.error(request, "Preencha os campos obrigatórios: Título, Data de início e Data de término.")
            return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})

        try:
            dt_inicio = datetime.fromisoformat(data_inicio_str)
            dt_fim = datetime.fromisoformat(data_fim_str)
            if dt_fim <= dt_inicio:
                messages.error(request, "A data de término deve ser posterior à data de início.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})
        except ValueError:
            messages.error(request, "Formato de data e hora inválido.")
            return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})

        limite_vagas = None
        if limite_vagas_str:
            try:
                limite_vagas = int(limite_vagas_str)
                if limite_vagas <= 0:
                    messages.error(request, "O limite de vagas deve ser um número maior que zero.")
                    return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})
            except ValueError:
                messages.error(request, "O limite de vagas deve ser um número inteiro válido.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})

        imagem_capa_url = evento.get("imagem_capa_url")
        if "imagem_capa" in request.FILES:
            arquivo = request.FILES["imagem_capa"]
            ext = arquivo.name.split(".")[-1].lower()
            if ext not in ["jpg", "jpeg", "png", "webp"]:
                messages.error(request, "Formato de imagem inválido. Utilize JPG, PNG ou WEBP.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})
            if arquivo.size > 5 * 1024 * 1024:
                messages.error(request, "A imagem de capa deve ter no máximo 5 MB.")
                return render(request, "eventos/organizador/form_evento.html", {"modo": "editar", "evento": evento})

            caminho_arquivo = f"capas/{usuario_id}_{uuid.uuid4().hex[:8]}.{ext}"
            nova_url = upload_arquivo_supabase(arquivo, "eventos", caminho_arquivo, access_token)
            if nova_url:
                imagem_capa_url = nova_url
            else:
                messages.warning(request, "Não foi possível atualizar a imagem de capa. A imagem anterior será mantida.")

        if acao == "publicar":
            status = "PUBLICADO"
        elif acao == "rascunho":
            status = "RASCUNHO"
        else:
            status = evento.get("status", "RASCUNHO")

        payload = {
            "titulo": titulo,
            "descricao": descricao,
            "local": local,
            "data_inicio": dt_inicio.isoformat(),
            "data_fim": dt_fim.isoformat(),
            "limite_vagas": limite_vagas,
            "status": status,
            "imagem_capa_url": imagem_capa_url,
            "atualizado_em": timezone.now().isoformat(),
        }

        try:
            resposta_update = requests.patch(
                f"{settings.SUPABASE_URL}/rest/v1/eventos",
                headers={
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                params={
                    "id": f"eq.{evento_id}",
                    "organizador_id": f"eq.{usuario_id}",
                },
                json=payload,
                timeout=15,
            )

            if resposta_update.status_code in [200, 204]:
                messages.success(request, f"Evento '{titulo}' atualizado com sucesso!")
                return redirect("gerenciar_eventos")
            else:
                messages.error(request, "Erro ao atualizar o evento no Supabase.")

        except requests.RequestException:
            messages.error(request, "Erro ao conectar com o Supabase.")

    if evento.get("data_inicio"):
        try:
            dt = datetime.fromisoformat(evento["data_inicio"])
            evento["data_inicio_input"] = dt.strftime("%Y-%m-%dT%H:%M")
        except Exception:
            evento["data_inicio_input"] = str(evento["data_inicio"])[:16]

    if evento.get("data_fim"):
        try:
            dt = datetime.fromisoformat(evento["data_fim"])
            evento["data_fim_input"] = dt.strftime("%Y-%m-%dT%H:%M")
        except Exception:
            evento["data_fim_input"] = str(evento["data_fim"])[:16]

    return render(
        request,
        "eventos/organizador/form_evento.html",
        {"modo": "editar", "evento": evento},
    )


def excluir_evento(request, evento_id):
    """
    Exclui um evento pertencente ao organizador logado.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        messages.error(request, "Operação inválida.")
        return redirect("gerenciar_eventos")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    try:
        resposta = requests.delete(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers={
                "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                "Authorization": f"Bearer {access_token}",
            },
            params={
                "id": f"eq.{evento_id}",
                "organizador_id": f"eq.{usuario_id}",
            },
            timeout=15,
        )

        if resposta.status_code in [200, 204]:
            messages.success(request, "Evento excluído com sucesso!")
        else:
            messages.error(request, "Não foi possível excluir o evento.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    return redirect("gerenciar_eventos")


def gerenciar_inscricoes(request):
    """
    Lista e gerencia os participantes inscritos nos eventos do organizador.
    Permite filtrar participantes por evento, por situação da inscrição e buscar por nome/e-mail.
    """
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
        # 1. Buscar todos os eventos deste organizador para alimentar o filtro e mapear nomes
        resposta_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,data_inicio,status,limite_vagas",
                "organizador_id": f"eq.{usuario_id}",
                "order": "data_inicio.desc",
            },
            timeout=15,
        )

        eventos = resposta_eventos.json() if resposta_eventos.status_code == 200 else []
        mapa_eventos = {e["id"]: e for e in eventos}
        evento_ids = list(mapa_eventos.keys())

        # Se o organizador ainda não possui eventos cadastrados
        if not evento_ids:
            return render(
                request,
                "eventos/organizador/inscricoes.html",
                {
                    "inscricoes": [],
                    "eventos": [],
                    "evento_selecionado": "",
                    "status_selecionado": "",
                    "busca": "",
                    "total_inscricoes": 0,
                    "total_confirmadas": 0,
                    "total_pendentes": 0,
                    "total_canceladas": 0,
                    "total_presencas": 0,
                },
            )

        # 2. Obter parâmetros de filtros informados pelo usuário
        evento_filtro = request.GET.get("evento", "").strip()
        status_filtro = request.GET.get("status", "").strip().upper()
        termo_busca = request.GET.get("busca", "").strip().lower()

        # Validar evento filtrado: garantir que pertença ao organizador logado
        if evento_filtro:
            try:
                evento_filtro_id = int(evento_filtro)
                if evento_filtro_id in mapa_eventos:
                    ids_consulta = [evento_filtro_id]
                else:
                    ids_consulta = evento_ids
                    evento_filtro = ""
            except ValueError:
                ids_consulta = evento_ids
                evento_filtro = ""
        else:
            ids_consulta = evento_ids

        # 3. Consultar inscrições dos eventos selecionados no Supabase
        params_inscricoes = {
            "select": "id,evento_id,participante_id,status,presenca_confirmada,inscrito_em,atualizado_em",
            "evento_id": f"in.({','.join(map(str, ids_consulta))})",
            "order": "inscrito_em.desc",
        }

        if status_filtro:
            params_inscricoes["status"] = f"eq.{status_filtro}"

        resposta_inscricoes = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params=params_inscricoes,
            timeout=15,
        )

        inscricoes_brutas = resposta_inscricoes.json() if resposta_inscricoes.status_code == 200 else []

        # 4. Obter dados cadastrais dos participantes na tabela 'perfis'
        participante_ids = list({i["participante_id"] for i in inscricoes_brutas if i.get("participante_id")})
        mapa_perfis = {}

        if participante_ids:
            resposta_perfis = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/perfis",
                headers=headers,
                params={
                    "select": "id,nome_completo,email,foto_url",
                    "id": f"in.({','.join(participante_ids)})",
                },
                timeout=15,
            )
            if resposta_perfis.status_code == 200:
                for p in resposta_perfis.json():
                    mapa_perfis[p["id"]] = p

        # 5. Mesclar e formatar os dados para exibição
        inscricoes = []
        for i in inscricoes_brutas:
            evento_rel = mapa_eventos.get(i.get("evento_id"), {})
            perfil_rel = mapa_perfis.get(i.get("participante_id"), {})

            nome_participante = perfil_rel.get("nome_completo") or "Participante não identificado"
            email_participante = perfil_rel.get("email") or "Não informado"
            foto_participante = perfil_rel.get("foto_url")

            # Aplicação do filtro de busca por texto (nome ou e-mail)
            if termo_busca:
                if (termo_busca not in nome_participante.lower()) and (termo_busca not in email_participante.lower()):
                    continue

            inscricao_item = {
                "id": i.get("id"),
                "evento_id": i.get("evento_id"),
                "evento_titulo": evento_rel.get("titulo", "Evento"),
                "participante_id": i.get("participante_id"),
                "participante_nome": nome_participante,
                "participante_email": email_participante,
                "participante_foto": foto_participante,
                "status": i.get("status") or "CONFIRMADA",
                "presenca_confirmada": i.get("presenca_confirmada") is True,
                "inscrito_em": i.get("inscrito_em"),
            }
            inscricoes.append(inscricao_item)

        # 6. Indicadores quantitativos
        total_inscricoes = len(inscricoes)
        total_confirmadas = sum(1 for i in inscricoes if i["status"] == "CONFIRMADA")
        total_pendentes = sum(1 for i in inscricoes if i["status"] in ["PENDENTE", "RASCUNHO"])
        total_canceladas = sum(1 for i in inscricoes if i["status"] == "CANCELADA")
        total_presencas = sum(1 for i in inscricoes if i["presenca_confirmada"])

        contexto = {
            "inscricoes": inscricoes,
            "eventos": eventos,
            "evento_selecionado": evento_filtro,
            "status_selecionado": status_filtro,
            "busca": request.GET.get("busca", "").strip(),
            "total_inscricoes": total_inscricoes,
            "total_confirmadas": total_confirmadas,
            "total_pendentes": total_pendentes,
            "total_canceladas": total_canceladas,
            "total_presencas": total_presencas,
        }

        return render(
            request,
            "eventos/organizador/inscricoes.html",
            contexto,
        )

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")
        return render(
            request,
            "eventos/organizador/inscricoes.html",
            {
                "inscricoes": [],
                "eventos": [],
                "total_inscricoes": 0,
                "total_confirmadas": 0,
                "total_pendentes": 0,
                "total_canceladas": 0,
                "total_presencas": 0,
            },
        )


def alterar_status_inscricao(request, inscricao_id):
    """
    Permite ao organizador alterar o status de uma inscrição (CONFIRMADA, PENDENTE, CANCELADA).
    Garante que a inscrição pertença a um evento do próprio organizador.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        messages.error(request, "Operação inválida.")
        return redirect("gerenciar_inscricoes")

    novo_status = request.POST.get("status", "").strip().upper()
    if novo_status not in ["CONFIRMADA", "PENDENTE", "CANCELADA"]:
        messages.error(request, "Status de inscrição inválido.")
        return redirect("gerenciar_inscricoes")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    evento_filtro = request.POST.get("evento_filtro", "")

    try:
        # Verificar se a inscrição pertence a um evento administrado por este organizador
        resposta_inscricao = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "id": f"eq.{inscricao_id}",
                "select": "id,evento_id,eventos!inner(organizador_id)",
                "eventos.organizador_id": f"eq.{usuario_id}",
            },
            timeout=15,
        )

        if resposta_inscricao.status_code != 200 or not resposta_inscricao.json():
            messages.error(request, "Inscrição não encontrada ou você não tem permissão para alterá-la.")
            return redirect("gerenciar_inscricoes")

        # Atualizar status no Supabase
        resposta_patch = requests.patch(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={"id": f"eq.{inscricao_id}"},
            json={
                "status": novo_status,
                "atualizado_em": timezone.now().isoformat(),
            },
            timeout=15,
        )

        if resposta_patch.status_code in [200, 204]:
            messages.success(request, f"Situação da inscrição atualizada para {novo_status}.")
        else:
            messages.error(request, "Não foi possível atualizar a situação da inscrição.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    if evento_filtro:
        return redirect(f"/organizador/inscricoes/?evento={evento_filtro}")
    return redirect("gerenciar_inscricoes")


def controle_presenca(request):
    """
    Página dedicada para o controle e confirmação de presença dos participantes.
    Permite filtrar por evento, alternar presença individual ou em lote,
    visualizar quem compareceu e quem faltou, com cálculo de quórum.
    """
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
        # 1. Buscar todos os eventos do organizador
        resposta_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,data_inicio,data_fim,local,status,limite_vagas",
                "organizador_id": f"eq.{usuario_id}",
                "order": "data_inicio.desc",
            },
            timeout=15,
        )

        eventos = resposta_eventos.json() if resposta_eventos.status_code == 200 else []
        mapa_eventos = {e["id"]: e for e in eventos}

        if not eventos:
            return render(
                request,
                "eventos/organizador/presenca.html",
                {
                    "eventos": [],
                    "evento_atual": None,
                    "evento_selecionado_id": None,
                    "participantes": [],
                    "total_inscritos": 0,
                    "total_presentes": 0,
                    "total_ausentes": 0,
                    "taxa_presenca": 0,
                },
            )

        # 2. Identificar evento selecionado
        evento_id_param = request.GET.get("evento", "").strip()
        evento_selecionado_id = None

        if evento_id_param:
            try:
                eid = int(evento_id_param)
                if eid in mapa_eventos:
                    evento_selecionado_id = eid
            except ValueError:
                pass

        if not evento_selecionado_id:
            evento_selecionado_id = eventos[0]["id"]

        evento_atual = mapa_eventos.get(evento_selecionado_id)

        # 3. Filtros adicionais (situação da presença e busca por participante)
        filtro_presenca = request.GET.get("presenca", "").strip()
        termo_busca = request.GET.get("busca", "").strip().lower()

        # 4. Consultar inscrições do evento selecionado (não canceladas)
        resposta_inscricoes = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "select": "id,evento_id,participante_id,status,presenca_confirmada,inscrito_em,atualizado_em",
                "evento_id": f"eq.{evento_selecionado_id}",
                "status": "neq.CANCELADA",
                "order": "inscrito_em.asc",
            },
            timeout=15,
        )

        inscricoes_brutas = resposta_inscricoes.json() if resposta_inscricoes.status_code == 200 else []

        # 5. Buscar perfis dos participantes
        participante_ids = list({i["participante_id"] for i in inscricoes_brutas if i.get("participante_id")})
        mapa_perfis = {}

        if participante_ids:
            resposta_perfis = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/perfis",
                headers=headers,
                params={
                    "select": "id,nome_completo,email,foto_url",
                    "id": f"in.({','.join(participante_ids)})",
                },
                timeout=15,
            )
            if resposta_perfis.status_code == 200:
                for p in resposta_perfis.json():
                    mapa_perfis[p["id"]] = p

        # 6. Buscar certificados já emitidos para essas inscrições
        mapa_certificados = {}
        if inscricoes_brutas:
            insc_ids = [str(i["id"]) for i in inscricoes_brutas]
            try:
                resp_cert = requests.get(
                    f"{settings.SUPABASE_URL}/rest/v1/certificados",
                    headers=headers,
                    params={
                        "select": "id,inscricao_id,codigo_validacao,revogado,arquivo_url",
                        "inscricao_id": f"in.({','.join(insc_ids)})",
                        "revogado": "eq.false",
                    },
                    timeout=15,
                )
                if resp_cert.status_code == 200:
                    for c in resp_cert.json():
                        mapa_certificados[c["inscricao_id"]] = c
            except requests.RequestException:
                pass

        # 7. Montar lista de participantes com status de presença e certificado
        participantes = []
        total_presentes = 0
        total_ausentes = 0

        for i in inscricoes_brutas:
            perfil = mapa_perfis.get(i.get("participante_id"), {})
            nome = perfil.get("nome_completo") or "Participante não identificado"
            email = perfil.get("email") or "Não informado"
            foto = perfil.get("foto_url")
            presenca = i.get("presenca_confirmada") is True

            if presenca:
                total_presentes += 1
            else:
                total_ausentes += 1

            if filtro_presenca == "presente" and not presenca:
                continue
            if filtro_presenca == "ausente" and presenca:
                continue

            if termo_busca:
                if (termo_busca not in nome.lower()) and (termo_busca not in email.lower()):
                    continue

            participantes.append({
                "inscricao_id": i.get("id"),
                "participante_id": i.get("participante_id"),
                "nome": nome,
                "email": email,
                "foto": foto,
                "presenca_confirmada": presenca,
                "status_inscricao": i.get("status"),
                "inscrito_em": i.get("inscrito_em"),
                "certificado": mapa_certificados.get(i.get("id")),
            })

        total_inscritos = len(inscricoes_brutas)
        taxa_presenca = round((total_presentes / total_inscritos * 100), 1) if total_inscritos > 0 else 0

        contexto = {
            "eventos": eventos,
            "evento_atual": evento_atual,
            "evento_selecionado_id": evento_selecionado_id,
            "participantes": participantes,
            "total_inscritos": total_inscritos,
            "total_presentes": total_presentes,
            "total_ausentes": total_ausentes,
            "taxa_presenca": taxa_presenca,
            "filtro_presenca": filtro_presenca,
            "busca": request.GET.get("busca", "").strip(),
        }

        return render(
            request,
            "eventos/organizador/presenca.html",
            contexto,
        )

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o banco de dados do Supabase.")
        return render(
            request,
            "eventos/organizador/presenca.html",
            {
                "eventos": [],
                "participantes": [],
                "total_inscritos": 0,
                "total_presentes": 0,
                "total_ausentes": 0,
                "taxa_presenca": 0,
            },
        )


def alternar_presenca(request, inscricao_id):
    """
    Alterna o status de presença (presenca_confirmada) de um participante individualmente.
    Garante que o evento pertença ao organizador autenticado.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        messages.error(request, "Método não permitido.")
        return redirect("controle_presenca")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    evento_id_origem = request.POST.get("evento_id", "")

    try:
        # Verificar se a inscrição pertence a um evento deste organizador e obter o status atual
        resposta_inscricao = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "id": f"eq.{inscricao_id}",
                "select": "id,evento_id,presenca_confirmada,eventos!inner(organizador_id)",
                "eventos.organizador_id": f"eq.{usuario_id}",
            },
            timeout=15,
        )

        if resposta_inscricao.status_code != 200 or not resposta_inscricao.json():
            messages.error(request, "Inscrição não encontrada ou você não tem permissão para alterá-la.")
            return redirect("controle_presenca")

        dados_inscricao = resposta_inscricao.json()[0]
        presenca_atual = dados_inscricao.get("presenca_confirmada") is True
        nova_presenca = not presenca_atual

        # Atualizar presenca_confirmada no Supabase
        resposta_patch = requests.patch(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={"id": f"eq.{inscricao_id}"},
            json={
                "presenca_confirmada": nova_presenca,
                "atualizado_em": timezone.now().isoformat(),
            },
            timeout=15,
        )

        if resposta_patch.status_code in [200, 204]:
            if nova_presenca:
                messages.success(request, "Presença confirmada com sucesso!")
            else:
                messages.info(request, "Presença desmarcada com sucesso.")
        else:
            messages.error(request, "Não foi possível atualizar a presença no Supabase.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    if evento_id_origem:
        return redirect(f"/organizador/presenca/?evento={evento_id_origem}")
    return redirect("controle_presenca")


def confirmar_todas_presencas(request):
    """
    Permite confirmar a presença de todos os participantes ativos de um evento de uma só vez.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("controle_presenca")

    evento_id = request.POST.get("evento_id")
    if not evento_id:
        messages.error(request, "Evento não informado.")
        return redirect("controle_presenca")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        # Validar se o evento pertence ao organizador
        resposta_evento = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "id": f"eq.{evento_id}",
                "organizador_id": f"eq.{usuario_id}",
                "select": "id",
            },
            timeout=15,
        )

        if resposta_evento.status_code != 200 or not resposta_evento.json():
            messages.error(request, "Evento inválido ou permissão negada.")
            return redirect("controle_presenca")

        # Atualizar presenca_confirmada para todos os inscritos não cancelados deste evento
        resposta_patch = requests.patch(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "evento_id": f"eq.{evento_id}",
                "status": "neq.CANCELADA",
            },
            json={
                "presenca_confirmada": True,
                "atualizado_em": timezone.now().isoformat(),
            },
            timeout=15,
        )

        if resposta_patch.status_code in [200, 204]:
            messages.success(request, "Todas as presenças deste evento foram confirmadas com sucesso!")
        else:
            messages.error(request, "Não foi possível confirmar as presenças.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    return redirect(f"/organizador/presenca/?evento={evento_id}")


# ====================================================================
# ÁREA DO ORGANIZADOR - ETAPA 4: GESTÃO E EMISSÃO DE CERTIFICADOS
# ====================================================================

def gerar_pdf_certificado(nome_participante, titulo_evento, local_evento, data_inicio_str, data_fim_str, codigo_validacao):
    """
    Gera um certificado acadêmico oficial em PDF de alta qualidade usando Pillow.
    Retorna uma tupla (BytesIO, nome_arquivo).
    """
    largura = 1600
    altura = 1100
    img = Image.new("RGB", (largura, altura), color="#fafbfc")
    draw = ImageDraw.Draw(img)

    # 1. Moldura externa elegante (Azul Marinho)
    draw.rectangle([35, 35, largura - 35, altura - 35], outline="#17203a", width=8)

    # 2. Moldura interna decorativa (Dourado / Âmbar)
    draw.rectangle([50, 50, largura - 50, altura - 50], outline="#d97706", width=3)

    # Cantos ornamentais
    canto = 30
    draw.rectangle([50, 50, 50 + canto, 50 + canto], fill="#d97706")
    draw.rectangle([largura - 50 - canto, 50, largura - 50, 50 + canto], fill="#d97706")
    draw.rectangle([50, altura - 50 - canto, 50 + canto, altura - 50], fill="#d97706")
    draw.rectangle([largura - 50 - canto, altura - 50 - canto, largura - 50, altura - 50], fill="#d97706")

    # Fontes
    try:
        f_inst = ImageFont.truetype("arial.ttf", 22)
        f_tit = ImageFont.truetype("arialbd.ttf", 52)
        f_sub = ImageFont.truetype("arial.ttf", 26)
        f_nome = ImageFont.truetype("arialbd.ttf", 44)
        f_corpo = ImageFont.truetype("arial.ttf", 24)
        f_ev = ImageFont.truetype("arialbd.ttf", 34)
        f_rodape = ImageFont.truetype("arial.ttf", 18)
        f_cod = ImageFont.truetype("arialbd.ttf", 20)
    except Exception:
        f_inst = f_tit = f_sub = f_nome = f_corpo = f_ev = f_rodape = f_cod = ImageFont.load_default()

    centro_x = largura // 2

    # Cabeçalho Institucional
    draw.text((centro_x, 120), "PLATAFORMA DE EVENTOS ACADÊMICOS", fill="#64748b", font=f_inst, anchor="mm")
    draw.text((centro_x, 190), "CERTIFICADO DE PARTICIPAÇÃO", fill="#17203a", font=f_tit, anchor="mm")

    # Linha divisória dourada
    draw.line([centro_x - 260, 240, centro_x + 260, 240], fill="#d97706", width=3)

    # Texto introdutório
    draw.text((centro_x, 320), "Certificamos para os devidos fins legais e acadêmicos que", fill="#334155", font=f_sub, anchor="mm")

    # Nome do Participante em destaque
    draw.text((centro_x, 400), nome_participante.upper(), fill="#1e3a8a", font=f_nome, anchor="mm")
    draw.line([300, 440, largura - 300, 440], fill="#cbd5e1", width=1)

    # Texto de participação
    draw.text((centro_x, 500), "participou com êxito do evento acadêmico", fill="#334155", font=f_sub, anchor="mm")

    # Título do Evento
    draw.text((centro_x, 570), f'"{titulo_evento}"', fill="#0f172a", font=f_ev, anchor="mm")

    # Local e Período
    periodo_texto = f"realizado em {local_evento or 'Campus Universitário'}"
    if data_inicio_str and data_fim_str:
        d_ini = data_inicio_str[:10]
        d_fim = data_fim_str[:10]
        if d_ini == d_fim:
            periodo_texto += f", no dia {d_ini}."
        else:
            periodo_texto += f", no período de {d_ini} a {d_fim}."
    else:
        periodo_texto += "."

    draw.text((centro_x, 640), periodo_texto, fill="#475569", font=f_corpo, anchor="mm")

    # Assinaturas da comissão
    draw.line([320, 850, 680, 850], fill="#64748b", width=2)
    draw.text((500, 875), "Comissão Organizadora", fill="#475569", font=f_corpo, anchor="mm")

    draw.line([920, 850, 1280, 850], fill="#64748b", width=2)
    draw.text((1100, 875), "Coordenação de Extensão e Eventos", fill="#475569", font=f_corpo, anchor="mm")

    # Faixa inferior de validação e autenticidade
    draw.rectangle([70, altura - 130, largura - 70, altura - 70], fill="#f1f5f9", outline="#e2e8f0")
    draw.text((95, altura - 100), f"Código de Autenticidade: {codigo_validacao}", fill="#1e293b", font=f_cod, anchor="lm")
    draw.text((largura - 95, altura - 100), "Documento registrado e assinado digitalmente pelo sistema", fill="#64748b", font=f_rodape, anchor="rm")

    buffer = BytesIO()
    img.save(buffer, format="PDF")
    buffer.seek(0)
    nome_arquivo = f"certificado_{codigo_validacao}.pdf"
    return buffer, nome_arquivo


def gerenciar_certificados(request):
    """
    Página do organizador para gerenciar, consultar, emitir e revogar certificados.
    Permite filtrar por evento, emitir para participantes presentes e revogar certificados.
    """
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
        # 1. Buscar todos os eventos do organizador
        resposta_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,data_inicio,data_fim,local,status",
                "organizador_id": f"eq.{usuario_id}",
                "order": "data_inicio.desc",
            },
            timeout=15,
        )
        eventos = resposta_eventos.json() if resposta_eventos.status_code == 200 else []
        mapa_eventos = {e["id"]: e for e in eventos}

        if not eventos:
            return render(
                request,
                "eventos/organizador/certificados.html",
                {
                    "eventos": [],
                    "evento_atual": None,
                    "evento_selecionado_id": None,
                    "certificados": [],
                    "total_certificados": 0,
                    "total_validos": 0,
                    "total_revogados": 0,
                    "total_aptos_sem_cert": 0,
                    "participantes_aptos": [],
                },
            )

        # 2. Identificar evento selecionado
        evento_param = request.GET.get("evento", "").strip()
        evento_selecionado_id = None
        if evento_param:
            try:
                eid = int(evento_param)
                if eid in mapa_eventos:
                    evento_selecionado_id = eid
            except ValueError:
                pass

        if not evento_selecionado_id:
            evento_selecionado_id = eventos[0]["id"]

        evento_atual = mapa_eventos.get(evento_selecionado_id)

        # 3. Filtros adicionais
        filtro_status = request.GET.get("status", "").strip()
        termo_busca = request.GET.get("busca", "").strip().lower()

        # 4. Buscar inscrições do evento selecionado com presença confirmada
        resp_insc = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "select": "id,evento_id,participante_id,status,presenca_confirmada,inscrito_em",
                "evento_id": f"eq.{evento_selecionado_id}",
                "status": "neq.CANCELADA",
            },
            timeout=15,
        )
        inscricoes_evento = resp_insc.json() if resp_insc.status_code == 200 else []
        mapa_inscricoes = {i["id"]: i for i in inscricoes_evento}

        # 5. Perfis dos participantes
        part_ids = list({i["participante_id"] for i in inscricoes_evento if i.get("participante_id")})
        mapa_perfis = {}
        if part_ids:
            resp_perfis = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/perfis",
                headers=headers,
                params={"select": "id,nome_completo,email,foto_url", "id": f"in.({','.join(part_ids)})"},
                timeout=15,
            )
            if resp_perfis.status_code == 200:
                for p in resp_perfis.json():
                    mapa_perfis[p["id"]] = p

        # 6. Buscar certificados das inscrições do evento
        certificados_lista = []
        insc_ids = [str(i["id"]) for i in inscricoes_evento]
        mapa_certificados_ativos = {}

        if insc_ids:
            params_cert = {
                "select": "id,inscricao_id,codigo_validacao,arquivo_url,emitido_em,revogado,motivo_revogacao,atualizado_em",
                "inscricao_id": f"in.({','.join(insc_ids)})",
                "order": "emitido_em.desc",
            }
            if filtro_status == "valido":
                params_cert["revogado"] = "eq.false"
            elif filtro_status == "revogado":
                params_cert["revogado"] = "eq.true"

            resp_cert = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/certificados",
                headers=headers,
                params=params_cert,
                timeout=15,
            )
            if resp_cert.status_code == 200:
                for c in resp_cert.json():
                    insc = mapa_inscricoes.get(c["inscricao_id"]) or {}
                    perfil = mapa_perfis.get(insc.get("participante_id")) or {}

                    item = {
                        "id": c["id"],
                        "inscricao_id": c["inscricao_id"],
                        "codigo_validacao": c["codigo_validacao"],
                        "arquivo_url": c["arquivo_url"],
                        "emitido_em": c["emitido_em"],
                        "revogado": c["revogado"],
                        "motivo_revogacao": c.get("motivo_revogacao"),
                        "participante_nome": perfil.get("nome_completo", "Não identificado"),
                        "participante_email": perfil.get("email", "Não informado"),
                        "participante_foto": perfil.get("foto_url"),
                        "evento_titulo": evento_atual.get("titulo", ""),
                    }

                    if termo_busca:
                        match_nome = termo_busca in item["participante_nome"].lower()
                        match_email = termo_busca in item["participante_email"].lower()
                        match_cod = termo_busca in item["codigo_validacao"].lower()
                        if not (match_nome or match_email or match_cod):
                            continue

                    certificados_lista.append(item)
                    if not c["revogado"]:
                        mapa_certificados_ativos[c["inscricao_id"]] = c

        # 7. Participantes aptos aguardando certificado (presença confirmada e sem certificado ativo)
        participantes_aptos = []
        for insc in inscricoes_evento:
            if insc.get("presenca_confirmada") and insc["id"] not in mapa_certificados_ativos:
                perfil = mapa_perfis.get(insc.get("participante_id")) or {}
                participantes_aptos.append({
                    "inscricao_id": insc["id"],
                    "nome_completo": perfil.get("nome_completo", "Participante"),
                    "email": perfil.get("email", ""),
                    "foto_url": perfil.get("foto_url"),
                })

        total_certificados = len(certificados_lista)
        total_validos = sum(1 for c in certificados_lista if not c["revogado"])
        total_revogados = sum(1 for c in certificados_lista if c["revogado"])
        total_aptos_sem_cert = len(participantes_aptos)

        contexto = {
            "eventos": eventos,
            "evento_atual": evento_atual,
            "evento_selecionado_id": evento_selecionado_id,
            "certificados": certificados_lista,
            "participantes_aptos": participantes_aptos,
            "total_certificados": total_certificados,
            "total_validos": total_validos,
            "total_revogados": total_revogados,
            "total_aptos_sem_cert": total_aptos_sem_cert,
            "filtro_status": filtro_status,
            "busca": termo_busca,
        }

        return render(request, "eventos/organizador/certificados.html", contexto)

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")
        return render(request, "eventos/organizador/certificados.html", {"eventos": [], "certificados": []})


def emitir_certificado_individual(request, inscricao_id):
    """
    Emite o certificado de conclusão/participação para um participante específico com presença confirmada.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("gerenciar_certificados")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")
    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        # 1. Consultar inscrição e evento correspondente
        resposta_inscricao = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "select": "id,evento_id,participante_id,status,presenca_confirmada,eventos(id,titulo,local,data_inicio,data_fim,organizador_id)",
                "id": f"eq.{inscricao_id}",
            },
            timeout=15,
        )
        if resposta_inscricao.status_code != 200 or not resposta_inscricao.json():
            messages.error(request, "Inscrição não encontrada.")
            return redirect("gerenciar_certificados")

        inscricao = resposta_inscricao.json()[0]
        evento = inscricao.get("eventos") or {}

        # 2. Segurança: validar se o organizador é dono do evento
        if str(evento.get("organizador_id")) != str(usuario_id):
            messages.error(request, "Você não tem permissão para emitir certificados para este evento.")
            return redirect("gerenciar_certificados")

        # 3. Regra de negócio: participante deve ter presença confirmada
        if not inscricao.get("presenca_confirmada"):
            messages.warning(request, "Não é possível emitir certificado para um participante sem presença confirmada.")
            return redirect("gerenciar_certificados")

        if inscricao.get("status") == "CANCELADA":
            messages.warning(request, "Não é possível emitir certificado para uma inscrição cancelada.")
            return redirect("gerenciar_certificados")

        # 4. Verificar se já existe certificado ativo
        resposta_existente = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={
                "select": "id,codigo_validacao,revogado",
                "inscricao_id": f"eq.{inscricao_id}",
                "revogado": "eq.false",
            },
            timeout=15,
        )
        if resposta_existente.status_code == 200 and resposta_existente.json():
            cert_existente = resposta_existente.json()[0]
            messages.info(request, f"Este participante já possui um certificado ativo: {cert_existente.get('codigo_validacao')}.")
            return redirect("gerenciar_certificados")

        # 5. Buscar perfil do participante
        participante_id = inscricao.get("participante_id")
        resposta_perfil = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/perfis",
            headers=headers,
            params={"select": "id,nome_completo,email", "id": f"eq.{participante_id}"},
            timeout=15,
        )
        nome_participante = "Participante"
        if resposta_perfil.status_code == 200 and resposta_perfil.json():
            nome_participante = resposta_perfil.json()[0].get("nome_completo") or "Participante"

        # 6. Gerar código único de autenticidade
        codigo_validacao = f"CERT-{timezone.now().year}-{uuid.uuid4().hex[:8].upper()}"

        # 7. Gerar PDF do certificado
        buffer, nome_arquivo = gerar_pdf_certificado(
            nome_participante=nome_participante,
            titulo_evento=evento.get("titulo", "Evento Acadêmico"),
            local_evento=evento.get("local", "Campus Acadêmico"),
            data_inicio_str=evento.get("data_inicio"),
            data_fim_str=evento.get("data_fim"),
            codigo_validacao=codigo_validacao,
        )

        # 8. Upload para Supabase Storage
        caminho_storage = f"{inscricao_id}_{codigo_validacao}.pdf"
        arquivo_url = upload_arquivo_supabase(buffer, "certificados", caminho_storage, access_token)
        if not arquivo_url:
            arquivo_url = f"/certificados/{codigo_validacao}/download/"

        # 9. Inserir registro na tabela certificados
        payload = {
            "inscricao_id": inscricao_id,
            "codigo_validacao": codigo_validacao,
            "arquivo_url": arquivo_url,
            "emitido_em": timezone.now().isoformat(),
            "revogado": False,
        }
        resposta_insert = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers={
                "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "Prefer": "return=representation",
            },
            json=payload,
            timeout=15,
        )

        if resposta_insert.status_code in [200, 201]:
            messages.success(request, f"Certificado emitido com sucesso para {nome_participante}! Código: {codigo_validacao}")
        else:
            messages.error(request, "Não foi possível registrar o certificado no Supabase.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    origem = request.POST.get("origem")
    if origem == "presenca":
        evento_id = request.POST.get("evento_id")
        return redirect(f"/organizador/presenca/?evento={evento_id}")
    return redirect("gerenciar_certificados")


def emitir_certificados_lote(request):
    """
    Emite certificados em lote para todos os participantes de um evento que possuem presença confirmada
    e ainda não receberam certificado ativo.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("gerenciar_certificados")

    evento_id = request.POST.get("evento_id")
    if not evento_id:
        messages.error(request, "Evento não selecionado.")
        return redirect("gerenciar_certificados")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")
    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        # 1. Validar se o evento pertence ao organizador
        resposta_evento = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,local,data_inicio,data_fim,organizador_id",
                "id": f"eq.{evento_id}",
                "organizador_id": f"eq.{usuario_id}",
            },
            timeout=15,
        )
        if resposta_evento.status_code != 200 or not resposta_evento.json():
            messages.error(request, "Evento não encontrado ou acesso não autorizado.")
            return redirect("gerenciar_certificados")

        evento = resposta_evento.json()[0]

        # 2. Buscar inscrições com presença confirmada
        resposta_insc = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "select": "id,participante_id,status,presenca_confirmada",
                "evento_id": f"eq.{evento_id}",
                "presenca_confirmada": "eq.true",
                "status": "neq.CANCELADA",
            },
            timeout=15,
        )
        inscricoes = resposta_insc.json() if resposta_insc.status_code == 200 else []
        if not inscricoes:
            messages.warning(request, "Não há participantes com presença confirmada para este evento.")
            return redirect(f"/organizador/certificados/?evento={evento_id}")

        # 3. Buscar certificados já existentes
        insc_ids = [str(i["id"]) for i in inscricoes]
        resposta_cert = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={
                "select": "id,inscricao_id,revogado",
                "inscricao_id": f"in.({','.join(insc_ids)})",
                "revogado": "eq.false",
            },
            timeout=15,
        )
        cert_existentes = resposta_cert.json() if resposta_cert.status_code == 200 else []
        insc_com_cert = {c["inscricao_id"] for c in cert_existentes}

        # Filtrar inscrições que ainda não receberam certificado
        insc_pendentes = [i for i in inscricoes if i["id"] not in insc_com_cert]

        if not insc_pendentes:
            messages.info(request, "Todos os participantes presentes já possuem certificados emitidos.")
            return redirect(f"/organizador/certificados/?evento={evento_id}")

        # 4. Buscar perfis dos participantes pendentes
        part_ids = list({i["participante_id"] for i in insc_pendentes if i.get("participante_id")})
        mapa_perfis = {}
        if part_ids:
            resposta_perfis = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/perfis",
                headers=headers,
                params={"select": "id,nome_completo", "id": f"in.({','.join(part_ids)})"},
                timeout=15,
            )
            if resposta_perfis.status_code == 200:
                for p in resposta_perfis.json():
                    mapa_perfis[p["id"]] = p.get("nome_completo")

        # 5. Emitir cada certificado
        total_emitidos = 0
        for insc in insc_pendentes:
            nome_part = mapa_perfis.get(insc.get("participante_id"), "Participante")
            codigo_validacao = f"CERT-{timezone.now().year}-{uuid.uuid4().hex[:8].upper()}"

            buffer, _ = gerar_pdf_certificado(
                nome_participante=nome_part,
                titulo_evento=evento.get("titulo", "Evento Acadêmico"),
                local_evento=evento.get("local", "Campus Acadêmico"),
                data_inicio_str=evento.get("data_inicio"),
                data_fim_str=evento.get("data_fim"),
                codigo_validacao=codigo_validacao,
            )

            caminho_storage = f"{insc['id']}_{codigo_validacao}.pdf"
            arquivo_url = upload_arquivo_supabase(buffer, "certificados", caminho_storage, access_token)
            if not arquivo_url:
                arquivo_url = f"/certificados/{codigo_validacao}/download/"

            resp_ins = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/certificados",
                headers={
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                json={
                    "inscricao_id": insc["id"],
                    "codigo_validacao": codigo_validacao,
                    "arquivo_url": arquivo_url,
                    "emitido_em": timezone.now().isoformat(),
                    "revogado": False,
                },
                timeout=15,
            )
            if resp_ins.status_code in [200, 201]:
                total_emitidos += 1

        messages.success(request, f"Emissão em lote concluída com sucesso! Foram emitidos {total_emitidos} certificado(s).")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase durante emissão em lote.")

    return redirect(f"/organizador/certificados/?evento={evento_id}")


def revogar_certificado(request, certificado_id):
    """
    Revoga um certificado emitido com registro opcional do motivo.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("gerenciar_certificados")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")
    motivo = request.POST.get("motivo", "").strip() or "Revogado pela coordenação do evento."

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        # 1. Buscar certificado e verificar se o evento pertence ao organizador
        resp_cert = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={
                "select": "id,codigo_validacao,inscricoes!inner(id,evento_id,eventos!inner(organizador_id))",
                "id": f"eq.{certificado_id}",
            },
            timeout=15,
        )
        if resp_cert.status_code != 200 or not resp_cert.json():
            messages.error(request, "Certificado não encontrado.")
            return redirect("gerenciar_certificados")

        cert = resp_cert.json()[0]
        org_id = cert.get("inscricoes", {}).get("eventos", {}).get("organizador_id")
        if str(org_id) != str(usuario_id):
            messages.error(request, "Você não tem permissão para revogar este certificado.")
            return redirect("gerenciar_certificados")

        # 2. Atualizar status para revogado
        resp_patch = requests.patch(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={"id": f"eq.{certificado_id}"},
            json={
                "revogado": True,
                "motivo_revogacao": motivo,
                "atualizado_em": timezone.now().isoformat(),
            },
            timeout=15,
        )
        if resp_patch.status_code in [200, 204]:
            messages.warning(request, f"Certificado {cert.get('codigo_validacao')} foi revogado com sucesso.")
        else:
            messages.error(request, "Não foi possível revogar o certificado no banco de dados.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    return redirect("gerenciar_certificados")


def reativar_certificado(request, certificado_id):
    """
    Reativa um certificado previamente revogado.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("gerenciar_certificados")

    access_token = request.session.get("supabase_access_token")
    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        resp_patch = requests.patch(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={"id": f"eq.{certificado_id}"},
            json={
                "revogado": False,
                "motivo_revogacao": None,
                "atualizado_em": timezone.now().isoformat(),
            },
            timeout=15,
        )
        if resp_patch.status_code in [200, 204]:
            messages.success(request, "Certificado reativado com sucesso!")
        else:
            messages.error(request, "Não foi possível reativar o certificado.")
    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    return redirect("gerenciar_certificados")


def baixar_certificado(request, codigo_validacao):
    """
    Permite baixar ou visualizar o PDF oficial do certificado.
    Se o arquivo estiver no Supabase Storage e acessível, redireciona; caso contrário, gera sob demanda.
    """
    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_PUBLISHABLE_KEY}",
    }

    try:
        resp = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/certificados",
            headers=headers,
            params={
                "select": "id,codigo_validacao,arquivo_url,revogado,inscricao_id,inscricoes(id,evento_id,participante_id,eventos(id,titulo,local,data_inicio,data_fim),perfis(nome_completo))",
                "codigo_validacao": f"eq.{codigo_validacao.strip()}",
            },
            timeout=15,
        )
        if resp.status_code != 200 or not resp.json():
            raise Http404("Certificado não encontrado.")

        cert = resp.json()[0]
        insc = cert.get("inscricoes") or {}
        evento = insc.get("eventos") or {}
        perfil = insc.get("perfis") or {}
        nome_part = perfil.get("nome_completo") or "Participante"

        # Se houver URL externa funcional do Supabase Storage
        arquivo_url = cert.get("arquivo_url") or ""
        if arquivo_url.startswith("http") and "/storage/v1/object/public/" in arquivo_url:
            return redirect(arquivo_url)

        # Geração dinâmica sob demanda
        buffer, nome_arquivo = gerar_pdf_certificado(
            nome_participante=nome_part,
            titulo_evento=evento.get("titulo", "Evento Acadêmico"),
            local_evento=evento.get("local", "Campus Acadêmico"),
            data_inicio_str=evento.get("data_inicio"),
            data_fim_str=evento.get("data_fim"),
            codigo_validacao=cert.get("codigo_validacao"),
        )
        return FileResponse(buffer, as_attachment=False, filename=nome_arquivo, content_type="application/pdf")

    except requests.RequestException:
        raise Http404("Erro ao consultar certificado.")


def validar_certificado(request, codigo=None):
    """
    Página pública para validação de autenticidade de certificados acadêmicos.
    Acessível por qualquer pessoa sem necessidade de login.
    """
    codigo_busca = (codigo or request.GET.get("codigo", "")).strip().upper()
    resultado = None
    erro = None

    if codigo_busca:
        headers = {
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_PUBLISHABLE_KEY}",
        }
        try:
            resp = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/certificados",
                headers=headers,
                params={
                    "select": "id,codigo_validacao,arquivo_url,emitido_em,revogado,motivo_revogacao,inscricao_id,inscricoes(id,evento_id,participante_id,eventos(id,titulo,local,data_inicio,data_fim),perfis(nome_completo))",
                    "codigo_validacao": f"eq.{codigo_busca}",
                },
                timeout=15,
            )
            if resp.status_code == 200 and resp.json():
                cert = resp.json()[0]
                insc = cert.get("inscricoes") or {}
                evento = insc.get("eventos") or {}
                perfil = insc.get("perfis") or {}

                resultado = {
                    "codigo": cert.get("codigo_validacao"),
                    "emitido_em": cert.get("emitido_em"),
                    "revogado": cert.get("revogado"),
                    "motivo_revogacao": cert.get("motivo_revogacao"),
                    "participante_nome": perfil.get("nome_completo") or "Participante não informado",
                    "evento_titulo": evento.get("titulo") or "Evento Acadêmico",
                    "evento_local": evento.get("local") or "Campus Acadêmico",
                    "evento_data_inicio": evento.get("data_inicio"),
                    "evento_data_fim": evento.get("data_fim"),
                    "arquivo_url": cert.get("arquivo_url"),
                }
            else:
                erro = "Certificado não localizado. Verifique se o código de autenticidade foi digitado corretamente."
        except requests.RequestException:
            erro = "Não foi possível validar o certificado no momento. Tente novamente mais tarde."

    return render(
        request,
        "eventos/validar_certificado.html",
        {
            "codigo_busca": codigo_busca,
            "resultado": resultado,
            "erro": erro,
        },
    )


# ====================================================================
# ÁREA DO ORGANIZADOR - ETAPA 5: GALERIA DE FOTOS DOS EVENTOS
# ====================================================================

def gerenciar_galeria(request):
    """
    Página do organizador para gerenciar a galeria de fotos dos seus eventos.
    Permite filtrar por evento, visualizar fotos cadastradas e enviar novas imagens.
    """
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
        # 1. Buscar todos os eventos do organizador
        resposta_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,data_inicio,data_fim,local,status,imagem_capa_url",
                "organizador_id": f"eq.{usuario_id}",
                "order": "data_inicio.desc",
            },
            timeout=15,
        )
        eventos = resposta_eventos.json() if resposta_eventos.status_code == 200 else []
        mapa_eventos = {e["id"]: e for e in eventos}

        if not eventos:
            return render(
                request,
                "eventos/organizador/galeria.html",
                {
                    "eventos": [],
                    "evento_atual": None,
                    "evento_selecionado_id": None,
                    "fotos": [],
                    "total_fotos_evento": 0,
                    "total_fotos_geral": 0,
                },
            )

        # 2. Identificar evento selecionado
        evento_param = request.GET.get("evento", "").strip()
        evento_selecionado_id = None
        if evento_param:
            try:
                eid = int(evento_param)
                if eid in mapa_eventos:
                    evento_selecionado_id = eid
            except ValueError:
                pass

        if not evento_selecionado_id:
            evento_selecionado_id = eventos[0]["id"]

        evento_atual = mapa_eventos.get(evento_selecionado_id)

        # 3. Buscar fotos do evento selecionado
        resposta_fotos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/fotos_evento",
            headers=headers,
            params={
                "select": "id,evento_id,imagem_url,legenda,criado_em,enviado_por",
                "evento_id": f"eq.{evento_selecionado_id}",
                "order": "criado_em.desc",
            },
            timeout=15,
        )
        fotos = resposta_fotos.json() if resposta_fotos.status_code == 200 else []

        # 4. Contagem geral de fotos de todos os eventos do organizador
        ids_eventos_str = [str(e["id"]) for e in eventos]
        total_fotos_geral = 0
        if ids_eventos_str:
            resp_total = requests.get(
                f"{settings.SUPABASE_URL}/rest/v1/fotos_evento",
                headers=headers,
                params={
                    "select": "id",
                    "evento_id": f"in.({','.join(ids_eventos_str)})",
                },
                timeout=15,
            )
            if resp_total.status_code == 200:
                total_fotos_geral = len(resp_total.json())

        total_fotos_evento = len(fotos)

        contexto = {
            "eventos": eventos,
            "evento_atual": evento_atual,
            "evento_selecionado_id": evento_selecionado_id,
            "fotos": fotos,
            "total_fotos_evento": total_fotos_evento,
            "total_fotos_geral": total_fotos_geral,
        }

        return render(request, "eventos/organizador/galeria.html", contexto)

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")
        return render(
            request,
            "eventos/organizador/galeria.html",
            {
                "eventos": [],
                "fotos": [],
                "total_fotos_evento": 0,
                "total_fotos_geral": 0,
            },
        )


def upload_fotos_galeria(request):
    """
    Processa o envio de uma ou múltiplas fotos para a galeria de um evento.
    Valida a posse do evento pelo organizador, faz upload no Supabase Storage e insere em fotos_evento.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("gerenciar_galeria")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")
    evento_id = request.POST.get("evento_id")
    legenda = request.POST.get("legenda", "").strip()

    if not evento_id:
        messages.error(request, "Evento não selecionado.")
        return redirect("gerenciar_galeria")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        # 1. Validar se o evento pertence ao organizador
        resp_evento = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,organizador_id",
                "id": f"eq.{evento_id}",
                "organizador_id": f"eq.{usuario_id}",
            },
            timeout=15,
        )
        if resp_evento.status_code != 200 or not resp_evento.json():
            messages.error(request, "Evento não encontrado ou permissão negada.")
            return redirect("gerenciar_galeria")

        # 2. Obter arquivos enviados (suporte a upload único e múltiplo)
        arquivos = request.FILES.getlist("fotos")
        if not arquivos and "foto" in request.FILES:
            arquivos = [request.FILES["foto"]]

        if not arquivos:
            messages.warning(request, "Nenhuma imagem foi selecionada para envio.")
            return redirect(f"/organizador/galeria/?evento={evento_id}")

        extensoes_permitidas = ["jpg", "jpeg", "png", "webp", "gif"]
        fotos_inseridas = 0
        erros_upload = 0

        for arquivo in arquivos:
            ext = arquivo.name.split(".")[-1].lower() if "." in arquivo.name else ""
            if ext not in extensoes_permitidas:
                erros_upload += 1
                continue

            # Upload para Supabase Storage (bucket 'eventos' na pasta galeria/)
            nome_unico = f"galeria/{evento_id}_{uuid.uuid4().hex[:8]}.{ext}"
            url_storage = upload_arquivo_supabase(arquivo, "eventos", nome_unico, access_token)

            if not url_storage:
                erros_upload += 1
                continue

            # Inserir registro na tabela fotos_evento
            payload = {
                "evento_id": int(evento_id),
                "imagem_url": url_storage,
                "legenda": legenda if len(arquivos) == 1 else "",
                "enviado_por": usuario_id,
                "criado_em": timezone.now().isoformat(),
            }

            resp_insert = requests.post(
                f"{settings.SUPABASE_URL}/rest/v1/fotos_evento",
                headers={
                    "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=15,
            )

            if resp_insert.status_code in [200, 201]:
                fotos_inseridas += 1
            else:
                erros_upload += 1

        if fotos_inseridas > 0:
            messages.success(request, f"{fotos_inseridas} foto(s) adicionada(s) à galeria com sucesso!")
        if erros_upload > 0:
            messages.warning(request, f"{erros_upload} arquivo(s) não puderam ser enviados. Verifique formato e conexão.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase durante o upload.")

    return redirect(f"/organizador/galeria/?evento={evento_id}")


def excluir_foto_galeria(request, foto_id):
    """
    Exclui uma foto da galeria após validar que o evento pertence ao organizador autenticado.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")
    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("gerenciar_galeria")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")
    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    try:
        # 1. Consultar a foto e o organizador do evento relacionado
        resp_foto = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/fotos_evento",
            headers=headers,
            params={
                "select": "id,evento_id,imagem_url,eventos!inner(id,organizador_id)",
                "id": f"eq.{foto_id}",
            },
            timeout=15,
        )
        if resp_foto.status_code != 200 or not resp_foto.json():
            messages.error(request, "Foto não encontrada.")
            return redirect("gerenciar_galeria")

        foto = resp_foto.json()[0]
        evento_id = foto.get("evento_id")
        organizador_id = foto.get("eventos", {}).get("organizador_id")

        if str(organizador_id) != str(usuario_id):
            messages.error(request, "Você não tem permissão para excluir esta foto.")
            return redirect("gerenciar_galeria")

        # 2. Excluir do banco de dados fotos_evento
        resp_del = requests.delete(
            f"{settings.SUPABASE_URL}/rest/v1/fotos_evento",
            headers=headers,
            params={"id": f"eq.{foto_id}"},
            timeout=15,
        )

        if resp_del.status_code in [200, 204]:
            messages.success(request, "Foto removida da galeria com sucesso.")
        else:
            messages.error(request, "Não foi possível excluir a foto.")

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

    evento_id_redirect = request.POST.get("evento_id", "")
    if evento_id_redirect:
        return redirect(f"/organizador/galeria/?evento={evento_id_redirect}")
    return redirect("gerenciar_galeria")

# =====================================================
# ÁREA DO ORGANIZADOR - ETAPA 6: CONSULTA DE AVALIAÇÕES
# =====================================================


def consultar_avaliacoes(request):
    """
    Permite ao organizador consultar as avaliações
    recebidas nos seus eventos.
    Somente leitura — exibe nota, comentário,
    participante e data de cada avaliação.
    """
    acesso = verificar_acesso(request, "ORGANIZADOR")

    if acesso:
        return acesso

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
    }

    avaliacoes = []
    eventos = []
    evento_selecionado = None
    media_notas = 0
    total_avaliacoes = 0
    distribuicao = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}

    try:
        # 1. Buscar eventos do organizador
        resp_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": "id,titulo,status",
                "organizador_id": f"eq.{usuario_id}",
                "order": "criado_em.desc",
            },
            timeout=15,
        )

        if resp_eventos.status_code == 200:
            eventos = resp_eventos.json()

        if not eventos:
            return render(
                request,
                "eventos/organizador/avaliacoes.html",
                {
                    "eventos": [],
                    "avaliacoes": [],
                    "evento_selecionado": None,
                    "media_notas": 0,
                    "total_avaliacoes": 0,
                    "distribuicao": distribuicao,
                },
            )

        # 2. Verificar se um evento foi selecionado
        evento_id_param = request.GET.get("evento", "")

        # Se não selecionou, pegar o primeiro
        if evento_id_param:
            try:
                evento_id_param = int(evento_id_param)
            except (ValueError, TypeError):
                evento_id_param = None
        else:
            evento_id_param = None

        # Validar que o evento pertence ao organizador
        ids_eventos = [e["id"] for e in eventos]

        if evento_id_param and evento_id_param in ids_eventos:
            evento_selecionado = evento_id_param
        else:
            evento_selecionado = ids_eventos[0]

        # Buscar o título do evento selecionado
        titulo_evento_selecionado = ""
        for ev in eventos:
            if ev["id"] == evento_selecionado:
                titulo_evento_selecionado = ev.get("titulo", "")
                break

        # 3. Buscar avaliações do evento selecionado
        resp_avaliacoes = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/avaliacoes",
            headers=headers,
            params={
                "select": "id,evento_id,participante_id,nota,comentario,criado_em",
                "evento_id": f"eq.{evento_selecionado}",
                "order": "criado_em.desc",
            },
            timeout=15,
        )

        if resp_avaliacoes.status_code == 200:
            avaliacoes = resp_avaliacoes.json()

        # 4. Buscar nomes dos participantes que avaliaram
        if avaliacoes:
            participante_ids = list(set(
                a["participante_id"] for a in avaliacoes
                if a.get("participante_id")
            ))

            if participante_ids:
                ids_formatados = ",".join(participante_ids)

                resp_perfis = requests.get(
                    f"{settings.SUPABASE_URL}/rest/v1/perfis",
                    headers=headers,
                    params={
                        "select": "id,nome_completo,foto_url",
                        "id": f"in.({ids_formatados})",
                    },
                    timeout=15,
                )

                perfis_map = {}
                if resp_perfis.status_code == 200:
                    for perfil in resp_perfis.json():
                        perfis_map[perfil["id"]] = perfil

                # Associar nome e foto ao avaliador
                for avaliacao in avaliacoes:
                    pid = avaliacao.get("participante_id", "")
                    perfil_info = perfis_map.get(pid, {})
                    avaliacao["nome_participante"] = (
                        perfil_info.get("nome_completo", "Participante")
                    )
                    avaliacao["foto_participante"] = (
                        perfil_info.get("foto_url", "")
                    )

            # 5. Calcular métricas
            total_avaliacoes = len(avaliacoes)
            soma_notas = sum(
                a.get("nota", 0) for a in avaliacoes
            )
            if total_avaliacoes > 0:
                media_notas = round(
                    soma_notas / total_avaliacoes, 1
                )

            # Distribuição de notas (1 a 5)
            for avaliacao in avaliacoes:
                nota = avaliacao.get("nota", 0)
                if 1 <= nota <= 5:
                    distribuicao[nota] += 1

        contexto = {
            "eventos": eventos,
            "avaliacoes": avaliacoes,
            "evento_selecionado": evento_selecionado,
            "titulo_evento_selecionado": titulo_evento_selecionado,
            "media_notas": media_notas,
            "total_avaliacoes": total_avaliacoes,
            "distribuicao": distribuicao,
        }

        return render(
            request,
            "eventos/organizador/avaliacoes.html",
            contexto,
        )

    except requests.RequestException:
        messages.error(
            request,
            "Erro ao conectar com o Supabase.",
        )

        return render(
            request,
            "eventos/organizador/avaliacoes.html",
            {
                "eventos": [],
                "avaliacoes": [],
                "evento_selecionado": None,
                "media_notas": 0,
                "total_avaliacoes": 0,
                "distribuicao": distribuicao,
            },
        )


def painel_administrador(request):
    acesso = verificar_acesso(request, "ADMINISTRADOR")

    if acesso:
        return acesso

    access_token = request.session.get("supabase_access_token")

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
        for evento in eventos:
            evento["data_inicio"] = converter_data_supabase(
                evento.get("data_inicio")
            )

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

    # Alterar o papel de um usuário
    if request.method == "POST":

        usuario_id = request.POST.get("usuario_id")
        novo_papel = request.POST.get("papel")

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
                timeout=15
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

    # Consultar os usuários
    try:
        resposta = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/papeis_usuario",
            headers=headers,
            params={
                "select": "usuario_id,papel,atualizado_em",
                "order": "atualizado_em.desc",
            },
            timeout=15
        )

        if resposta.status_code != 200:
            messages.error(request, "Não foi possível carregar os usuários.")
            usuarios = []
        else:
            usuarios = resposta.json()

        return render(
            request,
            "eventos/administrador/usuarios.html",
            {"usuarios": usuarios}
        )

    except requests.RequestException:
        messages.error(request, "Erro ao conectar com o Supabase.")

        return render(
            request,
            "eventos/administrador/usuarios.html",
            {"usuarios": []}
        )
    
def logout(request):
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

    try:
        # Buscar os dados atuais do perfil.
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
            messages.error(request, "Não foi possível carregar seu perfil.")
            perfil = {}
        else:
            dados = resposta.json()
            perfil = dados[0] if dados else {}

        if not perfil:
            messages.error(request, "Perfil não encontrado.")
            return render(
                request,
                "eventos/perfil.html",
                {"perfil": perfil},
            )
    except requests.RequestException:
        messages.error(request, "Não foi possível conectar ao Supabase.")
        perfil = {}

    return render(
        request,
        "eventos/perfil.html",
        {"perfil": perfil},
    )
