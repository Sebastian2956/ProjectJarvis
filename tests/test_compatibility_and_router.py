from __future__ import annotations

import inspect
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BIGBRAIN = ROOT / "bigbrain"
if str(BIGBRAIN) not in sys.path:
    sys.path.insert(0, str(BIGBRAIN))

import context
import jarvis_core
import models
import router


class LegacyCompatibilityTests(unittest.TestCase):
    def test_existing_entry_points_keep_their_original_required_arguments(self):
        self.assertEqual(
            list(inspect.signature(jarvis_core.handle_user_input).parameters),
            ["user_input"],
        )

        voice_parameters = inspect.signature(
            jarvis_core.stream_voice_response
        ).parameters
        self.assertEqual(voice_parameters["user_input"].default, inspect.Parameter.empty)
        for name in (
            "response_model",
            "history",
            "require_command_confirmation",
            "browser_lock",
        ):
            self.assertIsNot(voice_parameters[name].default, inspect.Parameter.empty)

        for function in (
            models.ask_deepseek,
            models.ask_qwen_coder,
            models.stream_deepseek,
            models.stream_qwen_coder,
        ):
            parameters = inspect.signature(function).parameters
            self.assertIsNone(parameters["model"].default)

        self.assertIsNone(inspect.signature(context.add_message).parameters["history"].default)
        self.assertIsNone(
            inspect.signature(context.get_recent_history).parameters["history"].default
        )

    def test_legacy_terminal_call_still_runs_without_web_arguments(self):
        reasoning = lambda prompt: f"answer:{prompt}"

        with (
            patch.object(jarvis_core, "should_save_memory", return_value=False),
            patch.object(jarvis_core, "route_request", return_value="reasoning"),
            patch.object(jarvis_core, "build_context_prompt", return_value="context"),
            patch.dict(jarvis_core.TOOLS, {"reasoning": reasoning}),
            patch.object(jarvis_core, "add_message") as add_message,
        ):
            result = jarvis_core.handle_user_input("hello")

        self.assertEqual(result, "answer:context")
        self.assertEqual(add_message.call_count, 2)

    def test_legacy_voice_call_still_runs_with_only_user_input(self):
        def fake_stream(prompt, model=None):
            self.assertIsNone(model)
            yield {"type": "sentence", "text": "Hello."}
            yield {"type": "done", "text": "Hello.", "timings": {}}

        with (
            patch.object(jarvis_core, "should_save_memory", return_value=False),
            patch.object(jarvis_core, "route_request", return_value="reasoning"),
            patch.object(jarvis_core, "build_context_prompt", return_value="context"),
            patch.object(jarvis_core, "stream_deepseek", side_effect=fake_stream),
            patch.object(jarvis_core, "add_message"),
        ):
            events = list(jarvis_core.stream_voice_response("hello"))

        self.assertEqual([event["type"] for event in events], ["sentence", "done"])
        self.assertEqual(events[-1]["route"], "reasoning")

    def test_concurrent_voice_requests_keep_models_and_histories_isolated(self):
        barrier = threading.Barrier(2)
        histories = [[], []]

        def fake_stream(prompt, model=None):
            barrier.wait(timeout=5)
            yield {"type": "sentence", "text": f"Reply from {model}."}
            yield {
                "type": "done",
                "text": f"Reply from {model}.",
                "timings": {"llm_model": model},
            }

        def run_request(index, model):
            return list(
                jarvis_core.stream_voice_response(
                    f"request-{index}",
                    response_model=model,
                    history=histories[index],
                )
            )

        with (
            patch.object(jarvis_core, "should_save_memory", return_value=False),
            patch.object(jarvis_core, "route_request", return_value="reasoning"),
            patch.object(jarvis_core, "build_context_prompt", return_value="context"),
            patch.object(jarvis_core, "stream_deepseek", side_effect=fake_stream),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            futures = [
                executor.submit(run_request, 0, "model-a"),
                executor.submit(run_request, 1, "model-b"),
            ]
            results = [future.result(timeout=10) for future in futures]

        self.assertEqual(results[0][-1]["timings"]["llm_model"], "model-a")
        self.assertEqual(results[1][-1]["timings"]["llm_model"], "model-b")
        self.assertEqual(histories[0][0]["content"], "request-0")
        self.assertEqual(histories[0][1]["content"], "Reply from model-a.")
        self.assertEqual(histories[1][0]["content"], "request-1")
        self.assertEqual(histories[1][1]["content"], "Reply from model-b.")


class RouterParsingTests(unittest.TestCase):
    def test_explicit_tool_requests_use_deterministic_routes(self):
        examples = {
            "Search the web for today's weather": "browser",
            "Run the command Get-Location": "interpreter",
            "Review this code for bugs": "coding",
        }

        for request, expected in examples.items():
            with self.subTest(request=request):
                self.assertEqual(router.route_request(request), expected)

    def test_normal_and_ambiguous_requests_fall_back_to_reasoning(self):
        requests = [
            "Reply with exactly: Systems online.",
            "Hello Jarvis",
            "Help me plan my afternoon",
            "Tell me something interesting",
        ]

        for request in requests:
            with self.subTest(request=request):
                self.assertEqual(router.route_request(request), "reasoning")


if __name__ == "__main__":
    unittest.main()
