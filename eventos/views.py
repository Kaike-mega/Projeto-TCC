import os
import requests

from django.shortcuts import render
from django.conf import settings

def login(request):
    return render(request, 'eventos/login.html')

def lista_eventos(request):
    eventos = []
    erro = None

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")

    if not supabase_url or not supabase_key:
        erro = "Configure a URL e a chave do Supabase no arquivo .env."
        return render(
            request,
            "eventos/lista.html",
            {"eventos": eventos, "erro": erro},
        )

    url = f"{supabase_url}/rest/v1/eventos"

    headers = {
        "apikey": supabase_key,
        "Accept": "application/json",
    }

    parametros = {
        "select": "id,titulo,descricao,local,data_inicio,data_fim",
        "order": "data_inicio.asc",
    }

    try:
        resposta = requests.get(
            url,
            headers=headers,
            params=parametros,
            timeout=10,
        )

        resposta.raise_for_status()
        eventos = resposta.json()

    except requests.exceptions.Timeout:
        erro = "O Supabase demorou para responder. Tente novamente."

    except requests.exceptions.ConnectionError:
        erro = "Não foi possível conectar ao Supabase."

    except requests.exceptions.HTTPError:
        erro = (
            "O Supabase recusou a consulta. "
            "Confira a URL, a chave, a tabela e as permissões RLS."
        )

    except requests.exceptions.RequestException:
        erro = "Ocorreu um erro ao consultar a API."

    except ValueError:
        erro = "A API retornou uma resposta que não pôde ser interpretada."

    return render(
        request,
        "eventos/lista.html",
        {
            "eventos": eventos,
            "erro": erro,
        },
    )