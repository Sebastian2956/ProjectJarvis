# Project Jarvis

Project Jarvis is a local-first personal assistant built around a Python orchestration layer named `bigbrain`. It routes requests to local Ollama models, browser automation, a guarded PowerShell interpreter, persistent vector memory, speech-to-text, and text-to-speech with optional Applio/RVC voice conversion. It now includes a browser interface backed by an authenticated loopback companion.

The project currently targets Windows with an NVIDIA GPU. The default configuration assumes the repository lives at `C:\AI\ProjectJarvis` and that Applio is installed at `C:\AI\Tools\ApplioV3.6.2`.

## Features

- Text chat loop through `bigbrain/main.py`
- Voice mode with wake words through `bigbrain/voice_main.py`
- Web interface with Text, Voice, and Hybrid interaction modes
- Request-scoped selection from models already installed in Ollama
- Live idle, listening, thinking, speaking, and error states
- Local model routing through Ollama
- Specialized routes for browser, coding, interpreter, and general reasoning tasks
- Browser automation through `browser-use` and Playwright
- Guarded local PowerShell execution with basic dangerous-command blocking
- Short-term in-process conversation history
- Long-term ChromaDB memory backed by sentence-transformer embeddings
- STT server using `faster-whisper`
- TTS server using Coqui XTTS v2
- Optional Applio/RVC conversion for a custom Jarvis-style voice
- Manual experiment scripts for STT, TTS, browser automation, memory, and Applio training

## Repository Layout

```text
ProjectJarvis/
|-- bigbrain/                  # Main assistant code
|   |-- main.py                # Text REPL entry point
|   |-- voice_main.py          # Wake-word voice entry point
|   |-- jarvis_core.py         # Main request orchestration
|   |-- router.py              # LLM route selector
|   |-- models.py              # Ollama model calls
|   |-- tools.py               # Browser, coding, interpreter, reasoning tools
|   |-- memory_server.py       # Long-term memory HTTP server
|   |-- stt_server.py          # Speech-to-text HTTP server
|   |-- tts_server.py          # Text-to-speech HTTP server
|   |-- web_api.py             # Authenticated loopback web companion
|   |-- web_runtime.py         # Web sessions, validation, and service adapters
|   `-- safety.py              # Local command safety checks
|-- web/                       # React/Vinext browser interface
|-- docs/                      # Web startup and cleanup notes
|-- requirements/              # Separate dependency sets by subsystem
|-- scripts/                   # Launchers and side-effecting manual utilities
|-- voices/                    # Speaker/reference voice audio
|-- audio/                     # Generated audio and microphone captures
|-- memory/                    # Local ChromaDB data
|-- models/                    # Downloaded model caches
`-- applio_api.txt             # Notes/API output for Applio integration
```

The `audio/`, `memory/`, `models/`, virtual environment folders, logs, and model weight files are ignored by Git because they are generated or machine-specific.

## Requirements

### System Requirements

- Windows 10 or 11
- PowerShell
- Python 3.11 is recommended
- NVIDIA GPU with CUDA support for the default STT/TTS configuration
- Microphone and audio output device for voice mode
- Ollama installed and running
- Playwright browser dependencies for browser automation
- Applio running locally for custom RVC voice conversion
- Node.js 22.13 or newer for local frontend development

The code uses Windows-specific modules and paths, including `winsound`, PowerShell commands, and hard-coded `C:\AI\...` paths. Running on macOS or Linux will require code changes.

### Ollama Models

Check the models already installed before changing the local Ollama installation:

```powershell
ollama list
```

The web model picker lists installed models only and never downloads one. Its selection controls the response model for that request. Routing, browser-agent, search-rewrite, and interpreter-rewrite tasks retain the specialized defaults in `bigbrain/config.py`. The current defaults expect `deepseek-r1:7b` and `qwen2.5-coder:14b`; install a missing model only after confirming it is not already present and deciding that model is required.

Make sure the Ollama service is running before starting Jarvis.

### Applio

The TTS voice conversion path expects Applio to be available at:

```text
http://127.0.0.1:6969/
```

The default RVC files are referenced from:

```text
C:\AI\Tools\ApplioV3.6.2\logs\JarvisV2\JarvisV2_200e_1200s.pth
C:\AI\Tools\ApplioV3.6.2\logs\JarvisV2\JarvisV2.index
```

If you train or use a different model, update `RVC_MODEL` and `RVC_INDEX` in `bigbrain/tts_server.py`.

## Clone and Setup

Clone the repository:

```powershell
git clone <your-fork-url> C:\AI\ProjectJarvis
cd C:\AI\ProjectJarvis
```

This project is organized around multiple virtual environments because the agent, memory, STT, and TTS stacks have different heavy dependencies.

### Agent Environment

Use this environment for the text assistant, routing, browser automation, and core orchestration.

```powershell
python -m venv agent_venv
.\agent_venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements\requirements_agent.txt
playwright install chromium
```

### Memory Environment

Use this environment for the ChromaDB long-term memory server.

```powershell
python -m venv memory_venv
.\memory_venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements\requirements_memory.txt
```

### Speech-to-Text Environment

Use this environment for Whisper transcription.

```powershell
python -m venv stt_venv
.\stt_venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements\requirements_stt.txt
```

The default STT server loads `large-v3` on CUDA with `float16`. If you do not have a compatible GPU, edit `bigbrain/stt_server.py` and change the `WhisperModel` settings to a CPU-compatible configuration.

### Text-to-Speech Environment

Use this environment for XTTS and Applio voice conversion.

```powershell
python -m venv tts_venv
.\tts_venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements\requirements_tts.txt
```

This dependency set includes GPU-heavy packages and Coqui TTS from GitHub. Installation can take time and may require a CUDA-compatible PyTorch build for your machine.

## Running ProjectJarvis

### Recommended Launcher

The launcher directly invokes the correct interpreter from each virtual environment. Its existing default remains wake-word Voice mode:

| Command | Result |
| --- | --- |
| `.\scripts\start_jarvis.ps1` | Start all local services and existing Voice mode. |
| `.\scripts\start_jarvis.ps1 -Mode Voice` | Explicit form of the default. |
| `.\scripts\start_jarvis.ps1 -Mode Web` | Start local services and the loopback web companion without wake-word capture. |
| `.\scripts\start_jarvis.ps1 -Mode All` | Start the web companion and existing Voice mode together. |

Web mode listens only at `http://127.0.0.1:7040` and prints a bearer token in the companion window. Start the local frontend in another window:

```powershell
Set-Location C:\AI\ProjectJarvis\web
npm ci
npm run dev
```

Open `http://localhost:3000` or the exact allowed URL printed by the frontend, then pair with the token from the companion window. See [docs/web-app.md](docs/web-app.md) for origin configuration, hosted-frontend limitations, model behavior, and mode details.

### Terminal Text Mode

Start the memory server in one PowerShell window:

```powershell
cd C:\AI\ProjectJarvis
.\memory_venv\Scripts\Activate.ps1
python bigbrain\memory_server.py
```

Start the text assistant in a second PowerShell window:

```powershell
cd C:\AI\ProjectJarvis
.\agent_venv\Scripts\Activate.ps1
python bigbrain\main.py
```

Type `exit`, `quit`, or `bye` to stop the text loop.

### Manual Voice Startup

The launcher above is the normal startup path. For manual diagnosis, Voice mode needs these local services:

1. Ollama
2. Memory server on `127.0.0.1:7010`
3. STT server on `127.0.0.1:7020`
4. TTS server on `127.0.0.1:7030`
5. Applio on `127.0.0.1:6969` if using the default RVC conversion path

Start memory:

```powershell
cd C:\AI\ProjectJarvis
.\memory_venv\Scripts\Activate.ps1
python bigbrain\memory_server.py
```

Start STT:

```powershell
cd C:\AI\ProjectJarvis
.\stt_venv\Scripts\Activate.ps1
python bigbrain\stt_server.py
```

Start Applio separately and confirm it is listening at `http://127.0.0.1:6969/`.

Start TTS:

```powershell
cd C:\AI\ProjectJarvis
.\tts_venv\Scripts\Activate.ps1
python bigbrain\tts_server.py
```

Start voice mode:

```powershell
cd C:\AI\ProjectJarvis
.\agent_venv\Scripts\Activate.ps1
python bigbrain\voice_main.py
```

Wake words are:

- `jarvis`
- `hey jarvis`
- `ok jarvis`

Example:

```text
Jarvis, what is the weather in New York?
```

Shutdown commands include:

- `jarvis shutdown`
- `jarvis go offline`
- `jarvis stop listening`
- `jarvis power down`

## Local Services and Ports

| Service | File | Port |
| --- | --- | --- |
| Ollama | External service | `11434` |
| Applio | External app | `6969` |
| Memory server | `bigbrain/memory_server.py` | `7010` |
| STT server | `bigbrain/stt_server.py` | `7020` |
| TTS server | `bigbrain/tts_server.py` | `7030` |
| Web companion | `bigbrain/web_api.py` | `7040` |
| Frontend development server | `web/` | `3000` by default |

The Python services and companion bind to localhost. The clients default to localhost URLs:

- `bigbrain/memory_client.py`
- `bigbrain/voice_client.py`

Set `JARVIS_STT_URL` or `JARVIS_TTS_URL` if you move the STT or TTS services to different hosts or ports.

## How Routing Works

`bigbrain/jarvis_core.py` is the main entry point for user requests.

1. Explicit memory requests are detected by `bigbrain/memory_rules.py` and saved to ChromaDB.
2. Other requests are classified by `bigbrain/router.py`.
3. The selected route calls one of the tools in `bigbrain/tools.py`.
4. Responses and recent conversation history are stored in process memory by `bigbrain/context.py`.

Routes:

- `browser`: current information, websites, searches, URLs, prices, news, docs, releases
- `coding`: code writing, debugging, architecture, explanation, refactoring
- `interpreter`: local PowerShell commands and file/system inspection
- `reasoning`: general discussion, advice, planning, and conceptual answers

## Long-Term Memory

Long-term memory uses:

- ChromaDB persistent storage
- `sentence-transformers/all-MiniLM-L6-v2`
- Storage path: `C:\AI\ProjectJarvis\memory\chroma_db`

Memory is only saved when a user uses phrases such as:

- `remember that`
- `save this`
- `keep in mind`
- `for future reference`
- `from now on`

The old memory experiment writes to the real persistent store. Review its sample data before running it:

```powershell
.\memory_venv\Scripts\Activate.ps1
python scripts\memory_test.py
```

## Voice Pipeline

Voice mode streams the LLM response sentence by sentence, then pipelines each sentence through TTS, RVC, and ordered playback:

```text
microphone
  -> STT server / faster-whisper
  -> jarvis_core router and tools
  -> Ollama stream=True
  -> sentence boundary buffer
  -> queued TTS utterance chunks
      -> XTTS worker
      -> Applio RVC worker
      -> ordered playback worker
```

Generated audio files are written under `audio/`:

- `audio\mic_input.wav`
- `audio\output.wav`
- `audio\jarvis_final.wav`
- `audio\stream\*_xtts.wav`
- `audio\stream\*_final.wav`

The legacy `POST /speak` endpoint still accepts a full text response. Streaming voice mode uses:

- `POST /utterance/start`
- `POST /utterance/chunk`
- `POST /utterance/finish`

Set `JARVIS_PROFILE=1` before starting `voice_main.py` to print per-interaction timing for STT, routing, LLM streaming, TTS/RVC/playback, first audible response, and complete spoken response.

Reference voice samples are stored under `voices/`.

The browser voice path records and encodes WAV audio in the browser, sends it through the companion to the STT service, and returns generated WAV output to the browser for ordered playback. The server-side wake-word and speaker pipeline remains available in Voice and All launcher modes.

## Manual Utility Scripts

The `scripts/*_test.py` files are side-effecting experiments, not automated tests. They may write persistent memory, record audio, load GPU models, or open a visible browser. Review each file before running it.

| Script | Purpose |
| --- | --- |
| `scripts\memory_test.py` | Write and search a sample in the real memory store |
| `scripts\stt_test.py` | Record audio and run an older Whisper experiment; its input paths currently differ |
| `scripts\tts_test.py` | Generate a sample XTTS output |
| `scripts\browser_use_test.py` | Test browser-use with Ollama |
| `scripts\playwright_test.py` | Test Playwright browser launch |
| `scripts\convert_jarvis.py` | Convert XTTS output through Applio |
| `scripts\prepare_jarvis_v2_audio.py` | Prepare voice audio for Applio training |
| `scripts\train_applio_jarvis.py` | Train the original Applio Jarvis model |
| `scripts\train_applio_jarvis_v2.py` | Train the JarvisV2 Applio model |

Some scripts contain hard-coded absolute paths. Review each script before running it on a new machine.

## Configuration Notes

Several values are currently hard-coded:

- Project root: `C:\AI\ProjectJarvis`
- Applio root: `C:\AI\Tools\ApplioV3.6.2`
- ChromaDB path: `C:\AI\ProjectJarvis\memory\chroma_db`
- Whisper cache path: `C:\AI\ProjectJarvis\models\whisper`
- RVC model and index paths in `bigbrain\tts_server.py`
- STT/TTS device settings use CUDA by default

Runtime environment overrides are centralized in `bigbrain\config.py`:

- `JARVIS_PROFILE=1` prints latency timings after each voice interaction
- `JARVIS_MODEL_GENERAL` defaults to `deepseek-r1:7b`
- `JARVIS_MODEL_ROUTER` defaults to `deepseek-r1:7b`
- `JARVIS_MODEL_CODING` defaults to `qwen2.5-coder:14b`
- `JARVIS_MODEL_SEARCH_REWRITE` defaults to `deepseek-r1:7b`
- `JARVIS_MODEL_INTERPRETER_REWRITE` defaults to `qwen2.5-coder:14b`
- `JARVIS_MODEL_BROWSER` defaults to `qwen2.5-coder:14b`
- `JARVIS_OLLAMA_KEEP_ALIVE` defaults to `10m`
- `JARVIS_PLAYBACK_LEAD_IN_MS` defaults to `180` to avoid clipping the first syllable of short streamed audio chunks
- `JARVIS_WEB_ORIGINS` replaces the default exact-origin allowlist for the companion
- `JARVIS_WEB_TOKEN` optionally supplies a stable bearer token of at least 32 characters

If you fork the project and clone it somewhere else, update these files first:

- `scripts\start_jarvis.ps1`
- `bigbrain\memory_store.py`
- `bigbrain\stt_server.py`
- `bigbrain\tts_server.py`
- `scripts\*.py` files that reference `C:\AI\ProjectJarvis` or `C:\AI\Tools`

A future improvement would be to move these values into environment variables or a real config file.

## Security Notes

The interpreter route can execute local PowerShell commands. `bigbrain/safety.py` blocks many destructive commands and patterns, but this is not a complete sandbox. The web flow adds explicit, expiring, single-use command confirmation; it does not turn command execution into a sandbox.

Before exposing this assistant to other users or network access:

- Keep services bound to `127.0.0.1`
- Do not expose the interpreter route over the internet
- Keep the companion bearer token private and review every proposed command
- Review and tighten `bigbrain/safety.py`
- Avoid running the assistant as an administrator
- Treat browser automation as capable of interacting with live websites
- Do not commit secrets, model weights, generated memory, or private audio

A privately hosted frontend still depends on the companion running on the same Windows machine as the browser. Another device cannot reach that machine through its own `127.0.0.1`; an authenticated tunnel is a separate architecture and is not included. See [docs/web-app.md](docs/web-app.md).

## Troubleshooting

### Ollama model not found

Inspect the local inventory first:

```powershell
ollama list
```

Select one of the returned names in the web interface. Project Jarvis does not automatically install models. If a configured specialized model is absent, decide whether to install it or change the corresponding `JARVIS_MODEL_*` setting.

### Memory search/save fails

Start the memory server before running `main.py` or `voice_main.py`:

```powershell
.\memory_venv\Scripts\Activate.ps1
python bigbrain\memory_server.py
```

### Browser automation fails

Install the Playwright browser:

```powershell
.\agent_venv\Scripts\Activate.ps1
playwright install chromium
```

### STT fails to load Whisper

The default server uses CUDA:

```python
WhisperModel("large-v3", device="cuda", compute_type="float16")
```

Use a smaller model or CPU settings if your machine does not support this.

### TTS fails when connecting to Applio

Confirm Applio is running at:

```text
http://127.0.0.1:6969/
```

Also confirm that `RVC_MODEL` and `RVC_INDEX` in `bigbrain\tts_server.py` point to files that exist on your machine.

### Audio device errors

Check that Windows has a default microphone and output device configured. The STT server uses `sounddevice`, and the TTS server uses `winsound` for playback.

## Development Notes

- Keep generated files out of Git. The `.gitignore` already excludes virtual environments, model caches, memory databases, audio outputs, logs, and common model weight formats.
- Prefer adding new assistant behavior through `bigbrain/tools.py` and route selection through `bigbrain/router.py`.
- Keep long-running model servers alive instead of repeatedly loading models for each request.
- Review hard-coded paths when moving the project to another machine.
- Work on a feature branch, inspect `git status`, and preserve unrelated local changes.
- Keep commits small and human-readable; run relevant checks before each commit.
- Review the branch, changed files, test results, and commits before pushing. Do not push directly to `main` or `master` without explicit approval.

See [docs/cleanup-inventory.md](docs/cleanup-inventory.md) for verified legacy candidates and operational risks that were intentionally left in place.

## License

No license file is currently included. Add a license before publishing the repository publicly or accepting outside contributions.
