import requests
from django.conf import settings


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

        return {
            "total_notificacoes_nao_lidas": len(resposta.json())
        }

    except requests.exceptions.RequestException:
        return {
            "total_notificacoes_nao_lidas": 0
        }