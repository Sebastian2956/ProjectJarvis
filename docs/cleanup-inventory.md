# Cleanup Inventory

This inventory records cleanup candidates discovered during the web integration.
Nothing listed here has been deleted or moved.

| Classification | Files or area | Evidence | Current decision |
| --- | --- | --- | --- |
| Active | `bigbrain/memory_server.py`, `stt_server.py`, `tts_server.py`, `web_api.py` | `scripts/start_jarvis.ps1` launches these HTTP services in the current pipeline. | Keep. |
| Legacy candidate | `bigbrain/memory_worker.py`, `stt_worker.py`, `tts_worker.py` | Repository search found no launcher, import, or call sites for these process-style workers. The launcher uses the HTTP server files instead. | Keep until service behavior is covered well enough for a separate removal decision. |
| Manual experiment | `scripts/memory_test.py`, `stt_test.py`, `tts_test.py`, `browser_use_test.py`, `playwright_test.py` | They execute immediately, contain no automated assertions, and can write memory, record audio, load GPU models, or open a browser. `stt_test.py` records `test.wav` but transcribes `voices/SebVoice/test.wav`. | Keep outside the automated test suite; review before running. |
| Broad force-stop utility | `scripts/stop_jarvis.ps1` | It force-stops listeners on `6969`, `7010`, `7020`, `7030`, and `11434`, project Python processes, Applio processes, and every global `ollama` process. It does not list the new companion port `7040`, although the project-process sweep may still stop it. | Keep, but use only when a full machine-local shutdown is intended. |
| Reproducibility risk | `stt_venv/pyvenv.cfg` | It reports Python `3.13.13` but records a creation command targeting `C:\AI\ProjectJarvis\venv`, not `stt_venv`. | Rebuild and verify in a dedicated environment task; do not alter the working environment during integration. |
| Generated output | `audio/stream/`, `audio/jarvis_final.wav` | TTS writes runtime audio under `audio/`; `jarvis_final.wav` is already tracked while the directory is ignored. | Preserve for now. Add retention and untracking only in a separately approved cleanup. |

## Follow-Up Order

1. Add repeatable behavioral tests for terminal, web, STT, TTS, browser, memory,
   and command-safety paths.
2. Compare each legacy worker with the active server before removing it.
3. Move side-effecting experiments under an explicitly named manual-tools area
   only after references and operator workflows are checked.
4. Narrow the stop script so it records and stops only processes started by the
   launcher, including the web companion.
5. Add bounded retention for generated stream audio before clearing old output.

The active `models/`, `memory/`, `voices/JarvisV2/`, and command-safety files are
runtime data or current functionality, not cleanup candidates.
