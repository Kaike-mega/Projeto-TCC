from datetime import datetime, timezone
from io import BytesIO
import time
from unittest.mock import Mock, patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .context_processors import notificacoes_nao_lidas
from .views import _normalizar_datas


class SupabaseDateNormalizationTests(TestCase):
    def test_normalizes_nested_supabase_dates_for_templates(self):
        dados = {
            "data_inicio": "2026-12-02T18:30:00Z",
            "inscricao": {
                "criado_em": "2026-12-01T10:15:00+00:00",
            },
            "data_foto": "2026-11-30",
            "observacao": "2026-12-02",
        }

        normalizados = _normalizar_datas(dados)

        self.assertEqual(
            normalizados["data_inicio"],
            datetime(2026, 12, 2, 18, 30, tzinfo=timezone.utc),
        )
        self.assertEqual(
            normalizados["inscricao"]["criado_em"],
            datetime(2026, 12, 1, 10, 15, tzinfo=timezone.utc),
        )
        self.assertEqual(
            normalizados["data_foto"],
            datetime(2026, 11, 30),
        )
        self.assertEqual(normalizados["observacao"], "2026-12-02")


class MessageDisplayTests(TestCase):
    def test_flash_messages_are_displayed_once_on_shared_page_template(self):
        response = self.client.post(reverse("cadastro"), {})

        self.assertContains(response, "Preencha todos os campos.")
        self.assertEqual(
            response.content.count(
                "Preencha todos os campos.".encode("utf-8")
            ),
            1,
        )


class NotificationTests(TestCase):
    def test_preferences_page_does_not_create_preferences_on_get(self):
        session = self.client.session
        session["usuario_id"] = "user-id"
        session["papel"] = "PARTICIPANTE"
        session["supabase_access_token"] = "access-token"
        session["supabase_expires_at"] = time.time() + 3600
        session.save()

        preferences_response = Mock()
        preferences_response.json.return_value = []
        unread_response = Mock()
        unread_response.headers = {"Content-Range": "*/0"}
        unread_response.json.return_value = []

        with patch(
            "eventos.views.requests.get",
            side_effect=[preferences_response, unread_response],
        ), patch("eventos.views.requests.post") as post:
            response = self.client.get(
                reverse("configuracoes_notificacoes")
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["preferencias"]["avisos_eventos"])
        post.assert_not_called()

    def test_unread_count_requests_only_one_notification(self):
        request = Mock()
        request.session = {
            "usuario_id": "user-id",
            "supabase_access_token": "access-token",
        }
        response = Mock()
        response.headers = {"Content-Range": "0-0/12"}
        response.json.return_value = [{"id": 1}]

        with patch(
            "eventos.context_processors.requests.get",
            return_value=response,
        ) as get:
            context = notificacoes_nao_lidas(request)

        self.assertEqual(context["total_notificacoes_nao_lidas"], 12)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "0-0")


class EventRatingsTests(TestCase):
    def setUp(self):
        session = self.client.session
        session["usuario_id"] = "organizer-id"
        session["papel"] = "ORGANIZADOR"
        session["supabase_access_token"] = "access-token"
        session["supabase_expires_at"] = time.time() + 3600
        session.save()

    def test_organizer_sees_ratings_for_owned_events(self):
        events_response = Mock()
        events_response.status_code = 200
        events_response.json.return_value = [
            {
                "id": 13,
                "titulo": "Conferência",
                "inscricoes": [
                    {
                        "id": 55,
                        "avaliacoes": [
                            {
                                "id": 89,
                                "nota": 4,
                                "comentario": "Ótimo evento",
                                "criado_em": "2026-12-01T10:15:00Z",
                            },
                        ],
                    },
                ],
            },
        ]
        unread_response = Mock()
        unread_response.headers = {"Content-Range": "*/0"}
        unread_response.json.return_value = []

        with patch(
            "eventos.views.requests.get",
            side_effect=[events_response, unread_response],
        ) as get:
            response = self.client.get(reverse("avaliacoes_eventos"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ótimo evento")
        self.assertContains(response, "4,0/5")
        self.assertEqual(
            get.call_args_list[0].kwargs["params"]["organizador_id"],
            "eq.organizer-id",
        )

    def test_participant_can_delete_only_rating_for_owned_registration(self):
        session = self.client.session
        session["usuario_id"] = "participant-id"
        session["papel"] = "PARTICIPANTE"
        session.save()

        registration_response = Mock()
        registration_response.json.return_value = [{"id": 55}]
        rating_response = Mock()
        rating_response.json.return_value = [{"id": 89}]
        delete_response = Mock()
        delete_response.status_code = 204

        with patch(
            "eventos.views.requests.get",
            side_effect=[registration_response, rating_response],
        ), patch(
            "eventos.views.requests.delete",
            return_value=delete_response,
        ) as delete:
            response = self.client.post(
                reverse("minhas_avaliacoes"),
                {"acao": "excluir", "inscricao_id": "55"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("minhas_avaliacoes"))
        self.assertEqual(
            delete.call_args.kwargs["params"],
            {"id": "eq.89", "inscricao_id": "eq.55"},
        )


class EventCoverUploadTests(TestCase):
    def test_create_event_accepts_a_valid_cover_file(self):
        session = self.client.session
        session["usuario_id"] = "organizer-id"
        session["papel"] = "ORGANIZADOR"
        session["supabase_access_token"] = "access-token"
        session["supabase_expires_at"] = time.time() + 3600
        session.save()

        image_buffer = BytesIO()
        Image.new("RGB", (2, 2), color="blue").save(
            image_buffer,
            format="PNG",
        )
        image_file = SimpleUploadedFile(
            "cover.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )

        created_response = Mock()
        created_response.status_code = 201
        created_response.json.return_value = [{"id": 42}]
        upload_response = Mock()
        upload_response.status_code = 200
        patch_response = Mock()
        patch_response.status_code = 204

        with patch(
            "eventos.views.requests.post",
            side_effect=[created_response, upload_response],
        ) as post, patch(
            "eventos.views.requests.patch",
            return_value=patch_response,
        ) as patch_event:
            response = self.client.post(
                reverse("gerenciar_eventos"),
                {
                    "acao": "cadastrar",
                    "titulo": "Evento com capa",
                    "local": "Auditório",
                    "data_inicio": "2026-12-10T12:00",
                    "imagem_capa": image_file,
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(post.call_count, 2)
        self.assertIn("/42/capa-", post.call_args.args[0])
        self.assertTrue(
            patch_event.call_args.kwargs["json"]["imagem_capa_url"].endswith(
                ".png"
            )
        )


class OrganizerCertificateLinkTests(TestCase):
    def test_signed_certificate_url_includes_storage_api_prefix(self):
        session = self.client.session
        session["usuario_id"] = "organizer-id"
        session["papel"] = "ORGANIZADOR"
        session["supabase_access_token"] = "access-token"
        session["supabase_expires_at"] = time.time() + 3600
        session.save()

        certificates_response = Mock()
        certificates_response.json.return_value = [
            {
                "certificado_id": 7,
                "arquivo_url": "42/certificate.pdf",
                "revogado": False,
                "participante_nome": "Participante",
            },
        ]
        signed_url_response = Mock()
        signed_url_response.ok = True
        signed_url_response.json.return_value = {
            "signedURL": (
                "/object/sign/certificados/42/certificate.pdf?token=abc"
            ),
        }
        unread_response = Mock()
        unread_response.headers = {"Content-Range": "*/0"}
        unread_response.json.return_value = []

        with patch(
            "eventos.views.requests.post",
            side_effect=[certificates_response, signed_url_response],
        ), patch(
            "eventos.views.requests.get",
            return_value=unread_response,
        ):
            response = self.client.get(
                reverse("gerenciar_certificados_evento")
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["inscricoes"][0]["link_certificado"],
            (
                f"{settings.SUPABASE_URL}/storage/v1/"
                "object/sign/certificados/42/certificate.pdf?token=abc"
            ),
        )
