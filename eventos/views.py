import requests

from django.conf import settings
from django.contrib import messages
from django.shortcuts import render, redirect
from django.http import HttpResponse
from django.utils import timezone
from datetime import datetime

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



def inscrever_evento(request):
    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("painel_participante")

    evento_id = request.POST.get("evento_id", "").strip()

    if not evento_id.isdigit():
        messages.error(request, "Evento inválido.")
        return redirect("painel_participante")

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }

    try:
        # Conferir se o evento existe e está publicado.
        resposta_evento = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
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
            return redirect("painel_participante")

        if not resposta_evento.json():
            messages.error(
                request,
                "Este evento não está disponível para inscrição."
            )
            return redirect("painel_participante")

        # Criar a inscrição.
        resposta = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            json={
                "evento_id": int(evento_id),
                "participante_id": usuario_id,
            },
            timeout=15,
        )

        if resposta.status_code in [200, 201, 204]:
            messages.success(
                request,
                "Inscrição realizada com sucesso!"
            )

        elif resposta.status_code == 409:
            messages.warning(
                request,
                "Você já possui uma inscrição neste evento."
            )

        else:
            messages.error(
                request,
                "Não foi possível realizar sua inscrição. "
                "Verifique as permissões e tente novamente."
            )

    except requests.RequestException:
        messages.error(
            request,
            "Não foi possível conectar ao Supabase."
        )

    return redirect("painel_participante")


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
        # 1. Buscar inscrições do participante.
        resposta_inscricoes = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/inscricoes",
            headers=headers,
            params={
                "select": (
                    "id,evento_id,status,presenca_confirmada,inscrito_em,"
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

        # Identificar os eventos em que o participante já está inscrito.
        eventos_inscritos = {
            inscricao["evento_id"]
            for inscricao in inscricoes
        }

        # 2. Buscar eventos publicados.
        resposta_eventos = requests.get(
            f"{settings.SUPABASE_URL}/rest/v1/eventos",
            headers=headers,
            params={
                "select": (
                    "id,titulo,descricao,local,data_inicio,data_fim,"
                    "tipo,limite_vagas,imagem_capa_url,status"
                ),
                "status": "eq.PUBLICADO",
                "order": "data_inicio.asc",
            },
            timeout=15,
        )

        if resposta_eventos.status_code != 200:
            messages.error(
                request,
                "Não foi possível carregar os eventos disponíveis."
            )
            return render(
                request,
                "eventos/participante/dashboard.html",
                {"erro_dashboard": True},
            )

        eventos_disponiveis = resposta_eventos.json()

        # Marcar os eventos já inscritos e formatar as datas.
        for evento in eventos_disponiveis:
            evento["ja_inscrito"] = evento["id"] in eventos_inscritos

            data_inicio = evento.get("data_inicio")

            if data_inicio:
                data = datetime.fromisoformat(
                    data_inicio.replace("Z", "+00:00")
                )

                if timezone.is_aware(data):
                    data = timezone.localtime(data)

                evento["data_inicio_formatada"] = data.strftime(
                    "%d/%m/%Y às %H:%M"
                )

        # 3. Buscar certificados não revogados.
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

        # 4. Calcular informações reais.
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
            "eventos_disponiveis": eventos_disponiveis,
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

    except (ValueError, TypeError):
        messages.error(
            request,
            "Ocorreu um problema ao processar os dados dos eventos."
        )

        return render(
            request,
            "eventos/participante/dashboard.html",
            {"erro_dashboard": True},
        )

def inscrever_evento(request):

    acesso = verificar_acesso(request, "PARTICIPANTE")

    if acesso:
        return acesso

    if request.method != "POST":
        return redirect("painel_participante")

    evento_id = request.POST.get("evento_id", "").strip()

    if not evento_id.isdigit():
        messages.error(request, "Evento inválido.")
        return redirect("painel_participante")

    access_token = request.session.get("supabase_access_token")

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    try:
        resposta = requests.post(
            f"{settings.SUPABASE_URL}/rest/v1/rpc/inscrever_evento_com_vagas",
            headers=headers,
            json={
                "p_evento_id": int(evento_id),
            },
            timeout=20,
        )

        if resposta.status_code == 401:
            request.session.flush()
            messages.error(
                request,
                "Sua sessão expirou. Entre novamente."
            )
            return redirect("login")

        if resposta.status_code != 200:
            messages.error(
                request,
                "Não foi possível realizar a inscrição. "
                "Verifique se o evento está publicado."
            )
            return redirect("painel_participante")

        resultado = resposta.json()

        status = resultado.get("status")
        ja_existia = resultado.get("ja_existia", False)

        if ja_existia:
            messages.warning(
                request,
                "Você já possui uma inscrição neste evento."
            )

        elif status == "CONFIRMADA":
            messages.success(
                request,
                "Inscrição realizada com sucesso!"
            )

        elif status == "LISTA_ESPERA":
            messages.info(
                request,
                "O evento está lotado. Você foi adicionado à lista de espera."
            )

        else:
            messages.error(
                request,
                "Não foi possível identificar o resultado da inscrição."
            )

    except requests.RequestException:
        messages.error(
            request,
            "Não foi possível conectar ao Supabase."
        )

    except (ValueError, TypeError, AttributeError):
        messages.error(
            request,
            "Ocorreu um erro ao processar a inscrição."
        )

    return redirect("painel_participante")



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

        contexto = {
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

    # Salvar alterações
    if request.method == "POST":

        nome = request.POST.get("nome", "").strip()
        foto = request.FILES.get("foto")

        if not nome:
            messages.error(request, "Informe seu nome completo.")
            return redirect("meu_perfil")

        dados = {
            "nome_completo": nome,
            "atualizado_em": timezone.now().isoformat(),
        }

        try:
            if foto:
                conteudo = preparar_foto_perfil(foto)
                dados["foto_url"] = enviar_foto_perfil(
                    usuario_id,
                    access_token,
                    conteudo,
                )

            resposta = requests.patch(
                url_perfis,
                headers={**headers, "Prefer": "return=representation"},
                params={"id": f"eq.{usuario_id}"},
                json=dados,
                timeout=15,
            )

            if resposta.status_code == 401:
                request.session.flush()
                messages.error(
                    request,
                    "Sua sessão expirou. Entre novamente."
                )
                return redirect("login")

            # Com RLS, uma atualização bloqueada volta como lista vazia.
            if resposta.status_code == 200 and resposta.json():
                messages.success(request, "Perfil atualizado com sucesso.")
            else:
                messages.error(
                    request,
                    "Não foi possível atualizar seu perfil."
                )

        except FotoInvalida as erro:
            messages.error(request, str(erro))

        except FalhaUpload as erro:
            if erro.status_code in (400, 401):
                request.session.flush()
                messages.error(
                    request,
                    "Sua sessão expirou. Entre novamente."
                )
                return redirect("login")

            messages.error(request, "Não foi possível enviar a foto.")

        except requests.RequestException:
            messages.error(request, "Não foi possível conectar ao Supabase.")

        return redirect("meu_perfil")

    # Exibir o perfil
    perfil = {}

    try:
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
        else:
            dados = resposta.json()
            perfil = dados[0] if dados else {}

            if not perfil:
                messages.error(request, "Perfil não encontrado.")

    except requests.RequestException:
        messages.error(request, "Não foi possível conectar ao Supabase.")

    return render(request, "eventos/perfil.html", {"perfil": perfil})