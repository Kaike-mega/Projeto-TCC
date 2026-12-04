import logging

import requests
from django.conf import settings


logger = logging.getLogger(__name__)


def notificacoes_nao_lidas(request):

    usuario_id = request.session.get("usuario_id")
    access_token = request.session.get("supabase_access_token")

    if not usuario_id or not access_token:
        return {
            "total_notificacoes_nao_lidas": 0
        }

    url = f"{settings.SUPABASE_URL}/rest/v1/notificacoes"

    headers = {
        "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
        "Authorization": f"Bearer {access_token}",
        "Prefer": "count=exact",
        "Range": "0-0",
    }

    try:
        resposta = requests.get(
            url,
            headers=headers,
            params={
                "select": "id",
                "usuario_id": f"eq.{usuario_id}",
                "lida": "eq.false",
            },
            timeout=5,
        )

        resposta.raise_for_status()

        content_range = resposta.headers.get("Content-Range", "")

        if "/" in content_range:
            total = content_range.split("/")[-1]

            if total.isdigit():
                return {
                    "total_notificacoes_nao_lidas": int(total)
                }

        logger.warning(
            "A resposta do Supabase não informou a contagem de notificações."
        )
        return {
            "total_notificacoes_nao_lidas": 0
        }

    except requests.exceptions.RequestException:
        logger.warning(
            "Não foi possível carregar o contador de notificações não lidas.",
            exc_info=True,
        )
        return {
            "total_notificacoes_nao_lidas": 0
        }