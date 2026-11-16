from io import BytesIO

import requests
from django.conf import settings
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

TAMANHO_MAXIMO = 5 * 1024 * 1024
FORMATOS_ACEITOS = {"JPEG", "PNG", "WEBP"}
LADO_FINAL = 512


class FotoInvalida(Exception):
    pass


class FalhaUpload(Exception):
    def __init__(self, status_code):
        super().__init__(f"Falha no upload: {status_code}")
        self.status_code = status_code


def preparar_foto_perfil(arquivo):
    """Valida a imagem enviada e devolve os bytes de um JPEG 512x512."""

    if arquivo.size > TAMANHO_MAXIMO:
        raise FotoInvalida("A foto deve ter no máximo 5 MB.")

    try:
        imagem = Image.open(arquivo)
        formato = imagem.format
        imagem.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise FotoInvalida("O arquivo enviado não é uma imagem válida.")

    if formato not in FORMATOS_ACEITOS:
        raise FotoInvalida("Use uma imagem JPG, PNG ou WEBP.")

    # verify() invalida o objeto, então a imagem é aberta de novo.
    arquivo.seek(0)
    imagem = Image.open(arquivo)
    imagem = ImageOps.exif_transpose(imagem)
    imagem = imagem.convert("RGB")
    imagem = ImageOps.fit(
        imagem,
        (LADO_FINAL, LADO_FINAL),
        Image.Resampling.LANCZOS,
    )

    saida = BytesIO()
    imagem.save(saida, format="JPEG", quality=85, optimize=True)
    return saida.getvalue()


def enviar_foto_perfil(usuario_id, access_token, conteudo_jpeg):
    """Envia a foto ao Supabase Storage e devolve a URL pública."""

    bucket = settings.SUPABASE_BUCKET_PERFIS
    caminho = f"{usuario_id}/avatar.jpg"

    resposta = requests.post(
        f"{settings.SUPABASE_URL}/storage/v1/object/{bucket}/{caminho}",
        headers={
            "apikey": settings.SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "image/jpeg",
            "x-upsert": "true",
        },
        data=conteudo_jpeg,
        timeout=30,
    )

    if resposta.status_code not in (200, 201):
        raise FalhaUpload(resposta.status_code)

    versao = int(timezone.now().timestamp())

    return (
        f"{settings.SUPABASE_URL}/storage/v1/object/public/"
        f"{bucket}/{caminho}?v={versao}"
    )