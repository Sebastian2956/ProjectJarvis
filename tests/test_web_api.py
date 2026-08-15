from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIGBRAIN = ROOT / "bigbrain"
if str(BIGBRAIN) not in sys.path:
    sys.path.insert(0, str(BIGBRAIN))

from starlette.testclient import TestClient

import models as model_functions
import web_api
from tests._helpers import make_pcm_wav, parse_sse
from web_runtime import ApprovalStore, ModelCatalog, SessionStore, WebRuntimeError


TOKEN = "qa-token-that-is-at-least-thirty-two-characters"
ALLOWED_ORIGIN = "http://localhost:3000"


class FakeModelCatalog:
    default_model = "model-a"

    def __init__(self):
        self.models = ["model-a", "model-b"]

    def list(self):
        return list(self.models)

    def validate(self, model):
        if model not in self.models:
            raise WebRuntimeError(
                "model_not_installed",
                f"The model '{model}' is not installed locally.",
            )
        return model


class WebApiTests(unittest.TestCase):
    def setUp(self):
        self.sessions = SessionStore()
        self.approvals = ApprovalStore()
        self.models = FakeModelCatalog()
        self.patchers = [
            patch.object(web_api, "WEB_TOKEN", TOKEN),
            patch.object(web_api, "ALLOWED_ORIGINS", frozenset({ALLOWED_ORIGIN})),
            patch.object(web_api, "SESSIONS", self.sessions),
            patch.object(web_api, "APPROVALS", self.approvals),
            patch.object(web_api, "MODELS", self.models),
            patch.object(web_api, "GENERATION_SEMAPHORE", asyncio.Semaphore(2)),
        ]

        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.client = TestClient(web_api.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    @property
    def auth_headers(self):
        return {"Authorization": f"Bearer {TOKEN}"}

    def create_session(self):
        response = self.client.post("/api/sessions", headers=self.auth_headers)
        self.assertEqual(response.status_code, 201)
        return response.json()["session_id"]

    def test_health_is_public_but_protected_endpoints_require_bearer_token(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)

        unauthorized = self.client.get("/api/status")
        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(unauthorized.json()["error"]["code"], "unauthorized")

        services = {"ollama": {"ready": True}, "stt": {"ready": False}}
        with patch.object(web_api, "get_service_status", return_value=services):
            authorized = self.client.get(
                "/api/status",
                headers=self.auth_headers,
            )

        self.assertEqual(authorized.status_code, 200)
        self.assertFalse(authorized.json()["ready"])
        self.assertEqual(authorized.json()["services"], services)

    def test_exact_origin_cors_and_private_network_preflight(self):
        headers = {
            "Origin": ALLOWED_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type",
            "Access-Control-Request-Private-Network": "true",
        }
        allowed = self.client.options("/api/chat", headers=headers)

        self.assertEqual(allowed.status_code, 204)
        self.assertEqual(
            allowed.headers["access-control-allow-origin"],
            ALLOWED_ORIGIN,
        )
        self.assertEqual(
            allowed.headers["access-control-allow-private-network"],
            "true",
        )
        self.assertNotIn("*", allowed.headers["access-control-allow-origin"])

        rejected = self.client.options(
            "/api/chat",
            headers={**headers, "Origin": "https://untrusted.example"},
        )
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.json()["error"]["code"], "origin_not_allowed")
        self.assertNotIn("access-control-allow-origin", rejected.headers)

    def test_preflight_rejects_unapproved_headers(self):
        response = self.client.options(
            "/api/chat",
            headers={
                "Origin": ALLOWED_ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization, x-surprise",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "headers_not_allowed")

    def test_unknown_model_is_rejected_before_session_becomes_busy(self):
        session_id = self.create_session()
        response = self.client.post(
            "/api/chat",
            headers={**self.auth_headers, "Content-Type": "application/json"},
            json={
                "session_id": session_id,
                "message": "hello",
                "model": "not-installed",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "model_not_installed")
        self.assertFalse(self.sessions.get(session_id).busy)

    def test_model_and_history_are_request_scoped(self):
        first_session = self.create_session()
        second_session = self.create_session()
        captured = []

        def fake_stream(message, *, response_model, history, **kwargs):
            captured.append((message, response_model, id(history), list(history)))
            history.extend([
                {"role": "user", "content": message},
                {"role": "assistant", "content": f"reply-{response_model}"},
            ])
            yield {
                "type": "done",
                "route": "reasoning",
                "text": f"reply-{response_model}",
                "timings": {},
            }

        with patch.object(web_api, "stream_voice_response", side_effect=fake_stream):
            for session_id, model in (
                (first_session, "model-a"),
                (second_session, "model-b"),
            ):
                response = self.client.post(
                    "/api/chat",
                    headers={
                        **self.auth_headers,
                        "Content-Type": "application/json",
                    },
                    json={
                        "session_id": session_id,
                        "message": f"use {model}",
                        "model": model,
                    },
                )
                self.assertEqual(response.status_code, 200)

        self.assertEqual([item[1] for item in captured], ["model-a", "model-b"])
        self.assertNotEqual(captured[0][2], captured[1][2])
        self.assertEqual(captured[0][3], [])
        self.assertEqual(captured[1][3], [])
        self.assertEqual(
            self.sessions.get(first_session).history[-1]["content"],
            "reply-model-a",
        )
        self.assertEqual(
            self.sessions.get(second_session).history[-1]["content"],
            "reply-model-b",
        )

    def test_busy_session_returns_conflict(self):
        session_id = self.create_session()
        self.sessions.begin_chat(session_id)

        try:
            response = self.client.post(
                "/api/chat",
                headers={
                    **self.auth_headers,
                    "Content-Type": "application/json",
                },
                json={
                    "session_id": session_id,
                    "message": "hello",
                    "model": "model-a",
                },
            )
        finally:
            self.sessions.end_chat(session_id)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "session_busy")

    def test_sse_events_are_ordered_and_sentences_are_sequenced(self):
        session_id = self.create_session()

        def fake_stream(*args, **kwargs):
            yield {"type": "sentence", "text": "First sentence."}
            yield {"type": "sentence", "text": "Second sentence."}
            yield {
                "type": "done",
                "route": "reasoning",
                "text": "First sentence. Second sentence.",
                "timings": {"llm_total_s": 0.1},
            }

        with patch.object(web_api, "stream_voice_response", side_effect=fake_stream):
            response = self.client.post(
                "/api/chat",
                headers={
                    **self.auth_headers,
                    "Content-Type": "application/json",
                },
                json={
                    "session_id": session_id,
                    "message": "hello",
                    "model": "model-a",
                },
            )

        events = parse_sse(response.text)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        self.assertEqual(
            [name for name, _data in events],
            ["state", "sentence", "sentence", "done"],
        )
        self.assertEqual(events[0][1], {"state": "thinking"})
        self.assertEqual(events[1][1]["sequence"], 0)
        self.assertEqual(events[2][1]["sequence"], 1)
        self.assertEqual(events[3][1]["route"], "reasoning")
        self.assertFalse(self.sessions.get(session_id).busy)

    def test_command_confirmation_precedes_done_and_is_session_bound(self):
        session_id = self.create_session()

        def fake_stream(*args, **kwargs):
            yield {"type": "command_confirmation", "command": "Get-Location"}
            yield {
                "type": "done",
                "route": "interpreter",
                "text": "Ready for confirmation.",
                "timings": {},
            }

        with patch.object(web_api, "stream_voice_response", side_effect=fake_stream):
            response = self.client.post(
                "/api/chat",
                headers={
                    **self.auth_headers,
                    "Content-Type": "application/json",
                },
                json={
                    "session_id": session_id,
                    "message": "show location",
                    "model": "model-a",
                },
            )

        events = parse_sse(response.text)
        self.assertEqual(
            [name for name, _data in events],
            ["state", "command_confirmation", "done"],
        )
        approval_id = events[1][1]["approval_id"]

        with self.assertRaises(WebRuntimeError) as raised:
            self.approvals.consume(approval_id, "different-session")
        self.assertEqual(raised.exception.code, "approval_session_mismatch")
        self.assertEqual(
            self.approvals.consume(approval_id, session_id).command,
            "Get-Location",
        )

    def test_stt_accepts_raw_wav_and_enforces_media_and_body_limits(self):
        payload = make_pcm_wav()
        result = {"text": "hello", "language": "en", "timings": {}}

        with patch.object(web_api, "transcribe_wav", return_value=result) as transcribe:
            valid = self.client.post(
                "/api/stt",
                headers={
                    **self.auth_headers,
                    "Content-Type": "audio/wav",
                },
                content=payload,
            )

        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.json(), result)
        transcribe.assert_called_once_with(payload)

        wrong_type = self.client.post(
            "/api/stt",
            headers={
                **self.auth_headers,
                "Content-Type": "application/octet-stream",
            },
            content=payload,
        )
        self.assertEqual(wrong_type.status_code, 415)

        too_large = self.client.post(
            "/api/stt",
            headers={
                **self.auth_headers,
                "Content-Type": "audio/wav",
                "Content-Length": str(web_api.MAX_STT_BYTES + 1),
            },
            content=b"x",
        )
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(too_large.json()["error"]["code"], "request_too_large")

    def test_tts_contract_returns_wav_and_sequence_header(self):
        session_id = self.create_session()
        payload = make_pcm_wav()

        with patch.object(
            web_api,
            "synthesize_wav",
            return_value=(payload, 0.25),
        ) as synthesize:
            response = self.client.post(
                "/api/tts",
                headers={
                    **self.auth_headers,
                    "Content-Type": "application/json",
                },
                json={
                    "session_id": session_id,
                    "sequence": 7,
                    "text": "Ready.",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("audio/wav"))
        self.assertEqual(response.headers["x-jarvis-sequence"], "7")
        self.assertEqual(response.content, payload)
        synthesize.assert_called_once_with("Ready.")


class RealOllamaInventoryTests(unittest.TestCase):
    def test_models_endpoint_matches_real_local_inventory(self):
        expected = model_functions.list_installed_models()
        self.assertTrue(expected, "The local Ollama inventory is empty.")

        catalog = ModelCatalog(cache_seconds=0)
        with (
            patch.object(web_api, "WEB_TOKEN", TOKEN),
            patch.object(web_api, "MODELS", catalog),
            TestClient(web_api.app, raise_server_exceptions=False) as client,
        ):
            response = client.get(
                "/api/models",
                headers={"Authorization": f"Bearer {TOKEN}"},
            )

        self.assertEqual(response.status_code, 200)
        actual = [entry["name"] for entry in response.json()["models"]]
        self.assertEqual(actual, expected)
        self.assertTrue(
            all(isinstance(entry["selected"], bool) for entry in response.json()["models"])
        )


if __name__ == "__main__":
    unittest.main()
