from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAGE_PATH = ROOT / "web" / "app" / "page.tsx"


class FrontendApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PAGE_PATH.read_text(encoding="utf-8")

    def test_frontend_targets_loopback_companion_and_all_backend_routes(self):
        self.assertIn('const API_BASE = "http://127.0.0.1:7040"', self.source)

        for route in (
            "/api/health",
            "/api/status",
            "/api/models",
            "/api/sessions",
            "/api/chat",
            "/api/stt",
            "/api/tts",
            "/api/commands/",
        ):
            with self.subTest(route=route):
                self.assertIn(route, self.source)

    def test_auth_and_pairing_payloads_match_backend_contract(self):
        self.assertIn('headers.set("Authorization", `Bearer ${token}`)', self.source)
        self.assertIn('sessionStorage.setItem(TOKEN_STORAGE_KEY, cleanToken)', self.source)
        self.assertNotIn('localStorage.setItem(TOKEN_STORAGE_KEY', self.source)
        self.assertRegex(
            self.source,
            re.compile(
                r'readJson<\{ session_id: string \}>\("/api/sessions".*?method: "POST"',
                re.DOTALL,
            ),
        )

    def test_chat_and_sse_fields_match_backend_contract(self):
        self.assertRegex(
            self.source,
            re.compile(
                r'jarvisFetch\("/api/chat".*?JSON\.stringify\(\{\s*'
                r'session_id: sessionRef\.current,\s*message,\s*model: selectedModel',
                re.DOTALL,
            ),
        )

        for event_name in ("state", "sentence", "command_confirmation", "done", "error"):
            with self.subTest(event_name=event_name):
                self.assertIn(f'event === "{event_name}"', self.source)

        for field in ("approval_id", "command", "expires_at", "route", "text"):
            with self.subTest(field=field):
                self.assertIn(f"data.{field}", self.source)

    def test_voice_and_command_payloads_match_backend_contract(self):
        self.assertRegex(
            self.source,
            re.compile(
                r'jarvisFetch\("/api/stt".*?"Content-Type": "audio/wav".*?body: wav',
                re.DOTALL,
            ),
        )
        self.assertRegex(
            self.source,
            re.compile(
                r'jarvisFetch\("/api/tts".*?session_id: sessionRef\.current,\s*'
                r'sequence,\s*text',
                re.DOTALL,
            ),
        )
        self.assertRegex(
            self.source,
            re.compile(
                r'/api/commands/\$\{encodeURIComponent\(approval\.approvalId\)\}/execute'
                r'.*?JSON\.stringify\(\{ session_id: sessionRef\.current \}\)',
                re.DOTALL,
            ),
        )

    def test_browser_wav_encoder_matches_backend_format_limits(self):
        self.assertIn("const MAX_RECORDING_MS = 60_000", self.source)
        self.assertIn("const TARGET_SAMPLE_RATE = 16_000", self.source)
        self.assertIn('writeText(0, "RIFF")', self.source)
        self.assertIn('writeText(8, "WAVE")', self.source)
        self.assertIn("view.setUint16(22, 1, true)", self.source)
        self.assertIn("view.setUint16(34, 16, true)", self.source)

    def test_user_visible_model_label_has_no_mojibake(self):
        self.assertNotIn("Â·", self.source)


if __name__ == "__main__":
    unittest.main()
