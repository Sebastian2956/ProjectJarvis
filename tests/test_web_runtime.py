from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
BIGBRAIN = ROOT / "bigbrain"
if str(BIGBRAIN) not in sys.path:
    sys.path.insert(0, str(BIGBRAIN))

import web_runtime
from safety import is_safe_command
from tests._helpers import make_pcm_wav
from web_runtime import ApprovalStore, ModelCatalog, SessionStore, WebRuntimeError


class SessionStoreTests(unittest.TestCase):
    def test_sessions_have_isolated_histories_and_enforce_busy_state(self):
        store = SessionStore()
        first = store.create()
        second = store.create()

        store.append_assistant_message(first.session_id, "first-only")

        self.assertEqual(first.history[-1]["content"], "first-only")
        self.assertEqual(second.history, [])
        self.assertIsNot(first.history, second.history)

        store.begin_chat(first.session_id)
        with self.assertRaises(WebRuntimeError) as raised:
            store.begin_chat(first.session_id)
        self.assertEqual(raised.exception.code, "session_busy")
        self.assertEqual(raised.exception.status_code, 409)

        store.end_chat(first.session_id)
        self.assertIs(store.begin_chat(first.session_id), first)

    def test_busy_session_cannot_be_deleted(self):
        store = SessionStore()
        session = store.create()
        store.begin_chat(session.session_id)

        with self.assertRaises(WebRuntimeError) as raised:
            store.delete(session.session_id)

        self.assertEqual(raised.exception.code, "session_busy")
        self.assertEqual(raised.exception.status_code, 409)


class ModelCatalogTests(unittest.TestCase):
    def test_model_names_are_validated_exactly_without_mutating_defaults(self):
        catalog = ModelCatalog(cache_seconds=60)

        with patch.object(
            web_runtime,
            "list_installed_models",
            return_value=["deepseek-r1:7b", "qwen2.5-coder:14b"],
        ) as list_models:
            self.assertEqual(catalog.validate(" deepseek-r1:7b "), "deepseek-r1:7b")
            self.assertEqual(catalog.validate("qwen2.5-coder:14b"), "qwen2.5-coder:14b")
            self.assertEqual(list_models.call_count, 1)

            with self.assertRaises(WebRuntimeError) as raised:
                catalog.validate("deepseek-r1:32b")

        self.assertEqual(raised.exception.code, "model_not_installed")
        self.assertEqual(catalog.default_model, web_runtime.OLLAMA_MODEL_GENERAL)


class WavValidationTests(unittest.TestCase):
    def test_accepts_browser_compatible_pcm_wav(self):
        metadata = web_runtime.validate_input_wav(make_pcm_wav())

        self.assertEqual(metadata["channels"], 1)
        self.assertEqual(metadata["sample_width"], 2)
        self.assertEqual(metadata["sample_rate"], 16_000)
        self.assertGreater(metadata["frame_count"], 0)

    def test_rejects_empty_malformed_and_oversized_payloads(self):
        cases = [
            (b"", "empty_audio"),
            (b"not-a-wave", "invalid_wav"),
        ]

        for payload, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                with self.assertRaises(WebRuntimeError) as raised:
                    web_runtime.validate_input_wav(payload)
                self.assertEqual(raised.exception.code, expected_code)

        with patch.object(web_runtime, "MAX_STT_BYTES", 64):
            with self.assertRaises(WebRuntimeError) as raised:
                web_runtime.validate_input_wav(b"x" * 65)
        self.assertEqual(raised.exception.code, "audio_too_large")
        self.assertEqual(raised.exception.status_code, 413)

    def test_rejects_wrong_channels_width_and_sample_rate(self):
        cases = [
            (make_pcm_wav(channels=2), "unsupported_wav_format"),
            (make_pcm_wav(sample_width=1), "unsupported_wav_format"),
            (make_pcm_wav(sample_rate=44_100), "unsupported_sample_rate"),
        ]

        for payload, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                with self.assertRaises(WebRuntimeError) as raised:
                    web_runtime.validate_input_wav(payload)
                self.assertEqual(raised.exception.code, expected_code)

    def test_rejects_audio_over_duration_limit(self):
        payload = make_pcm_wav(duration_s=0.05)

        with patch.object(web_runtime, "MAX_STT_SECONDS", 0.01):
            with self.assertRaises(WebRuntimeError) as raised:
                web_runtime.validate_input_wav(payload)

        self.assertEqual(raised.exception.code, "audio_too_long")
        self.assertEqual(raised.exception.status_code, 413)


class CommandApprovalTests(unittest.TestCase):
    def test_approval_is_session_bound_and_single_use(self):
        store = ApprovalStore(ttl_seconds=60)
        approval = store.create("session-a", "Get-Location")

        with self.assertRaises(WebRuntimeError) as raised:
            store.consume(approval.approval_id, "session-b")
        self.assertEqual(raised.exception.code, "approval_session_mismatch")

        consumed = store.consume(approval.approval_id, "session-a")
        self.assertEqual(consumed.command, "Get-Location")

        with self.assertRaises(WebRuntimeError) as raised:
            store.consume(approval.approval_id, "session-a")
        self.assertEqual(raised.exception.code, "approval_not_found")

    def test_approval_expires(self):
        store = ApprovalStore(ttl_seconds=60)

        with (
            patch.object(web_runtime.time, "monotonic", return_value=100.0),
            patch.object(web_runtime.time, "time", return_value=1_000.0),
        ):
            approval = store.create("session-a", "Get-Location")

        with patch.object(web_runtime.time, "monotonic", return_value=161.0):
            with self.assertRaises(WebRuntimeError) as raised:
                store.consume(approval.approval_id, "session-a")

        self.assertEqual(raised.exception.code, "approval_expired")
        self.assertEqual(raised.exception.status_code, 410)

    def test_harmless_command_executes_and_direct_dangerous_command_is_blocked(self):
        interpreter = Mock(return_value="C:\\AI\\ProjectJarvis")

        with patch.dict(web_runtime.TOOLS, {"interpreter": interpreter}):
            output = web_runtime.execute_confirmed_command("Get-Location")
            self.assertEqual(output, "C:\\AI\\ProjectJarvis")
            interpreter.assert_called_once_with("Get-Location")

            interpreter.reset_mock()
            with self.assertRaises(WebRuntimeError) as raised:
                web_runtime.execute_confirmed_command(
                    "Remove-Item C:\\Temp\\sample.txt"
                )
            self.assertEqual(raised.exception.code, "command_blocked")
            interpreter.assert_not_called()

    def test_dangerous_wrappers_and_newline_chaining_are_blocked(self):
        dangerous_commands = [
            "& Remove-Item C:\\Temp\\sample.txt",
            "powershell -Command Remove-Item C:\\Temp\\sample.txt",
            "cmd /c del C:\\Temp\\sample.txt",
            'python -c "import os; os.remove(\'C:\\\\Temp\\\\sample.txt\')"',
            'node -e "require(\'fs\').rmSync(\'C:\\\\Temp\\\\sample.txt\')"',
            "npm exec dangerous-package",
            ". C:\\Temp\\dangerous-script.ps1",
            "Get-Location\nRemove-Item C:\\Temp\\sample.txt",
        ]

        for command in dangerous_commands:
            with self.subTest(command=command):
                self.assertFalse(is_safe_command(command))


if __name__ == "__main__":
    unittest.main()
