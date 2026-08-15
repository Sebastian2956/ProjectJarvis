# Project Jarvis Web App

The web app has two parts:

```text
browser frontend
  -> authenticated HTTP requests to 127.0.0.1:7040
  -> Project Jarvis companion
  -> existing router, Ollama, memory, browser, interpreter, STT, and TTS services
```

The companion stays on the Jarvis Windows machine and binds only to loopback. The
frontend can run locally or be privately hosted, but the browser using it must be
able to reach that same machine's `127.0.0.1:7040`.

## Prerequisites

- The four Python environments described in the root README: `agent_venv`,
  `memory_venv`, `stt_venv`, and `tts_venv`
- Ollama available on `127.0.0.1:11434`
- At least one locally installed Ollama model
- Applio available at the path expected by `scripts/start_jarvis.ps1`
- A CUDA-capable NVIDIA GPU for the current Whisper and XTTS configuration
- A microphone for Voice or Hybrid input
- Node.js 22.13 or newer and npm for local frontend development

Check local models before changing the Ollama installation:

```powershell
ollama list
```

The web app lists installed models only. It never pulls, creates, deletes, or
updates a model. The selected **Response model** is request-scoped. Router,
search-rewrite, interpreter-rewrite, and browser-agent models keep their
specialized values from `bigbrain/config.py`.

## Local Startup

From the repository root, start the local services and web companion:

```powershell
.\scripts\start_jarvis.ps1 -Mode Web
```

The launcher opens service windows for Ollama when needed, Applio, memory, STT,
TTS, and the companion. The companion prints a bearer token in its own window.
It listens at `http://127.0.0.1:7040`.

In another PowerShell window, install frontend dependencies once and start the
development server:

```powershell
Set-Location C:\AI\ProjectJarvis\web
npm ci
npm run dev
```

Open the exact URL printed by the development server. Prefer
`http://localhost:3000` or `http://127.0.0.1:3000`; an IPv6 URL such as
`http://[::1]:3000` is not in the companion's default origin list.

Paste the bearer token from the companion window into the pairing dialog. The
frontend stores it in browser `sessionStorage`, not in the deployed bundle, a
cookie, or the URL. Pair again after closing the browser session or restarting
the companion with a newly generated token.

## Launcher Modes

| Command | Behavior |
| --- | --- |
| `.\scripts\start_jarvis.ps1` | Starts the existing wake-word Voice mode. This remains the default. |
| `.\scripts\start_jarvis.ps1 -Mode Voice` | Explicit form of the existing default. It does not start the web companion. |
| `.\scripts\start_jarvis.ps1 -Mode Web` | Starts local services and the companion, then returns without starting wake-word capture. |
| `.\scripts\start_jarvis.ps1 -Mode All` | Starts local services and the companion, then runs the existing wake-word mode. |

The launcher currently validates and starts the full voice stack in every mode,
including Web mode. Applio, STT, and TTS must therefore be available even when
testing Text mode through this launcher.

## Interaction Modes

| Mode | Input | Output |
| --- | --- | --- |
| Text | Typed messages | Streamed text; microphone and automatic speech output are disabled. |
| Voice | Browser microphone recording | Audio is transcribed, submitted automatically, displayed, and spoken in the browser. |
| Hybrid | Typed messages or browser microphone | Responses are displayed and spoken when voice output is enabled. |

The interface reports `idle`, `listening`, `thinking`, `speaking`, and `error`
states. Browser recordings are capped at 60 seconds. Voice input is uploaded as
a WAV file to the local companion; voice output is returned to and played by the
browser rather than the server's speakers.

## Origins And Pairing

By default the companion accepts these exact frontend origins:

- `http://localhost:3000`
- `http://127.0.0.1:3000`
- `http://localhost:5173`
- `http://127.0.0.1:5173`

`JARVIS_WEB_ORIGINS` replaces that default list. It is a comma-separated list
of exact origins, including scheme, host, and port. Paths, credentials, query
strings, fragments, empty lists, and `*` are rejected. Include every local and
hosted origin that should work before launching the companion:

```powershell
$env:JARVIS_WEB_ORIGINS = "http://localhost:3000,https://jarvis.example.com"
.\scripts\start_jarvis.ps1 -Mode Web
```

The companion generates a new token for each launch by default. To use a stable
token, set a secret of at least 32 characters before starting it:

```powershell
$env:JARVIS_WEB_TOKEN = "replace-with-a-long-random-local-secret"
.\scripts\start_jarvis.ps1 -Mode Web
```

Do not commit the token or place it in frontend source. All companion endpoints
except minimal health and CORS preflight require `Authorization: Bearer <token>`.

## Hosted Frontend Limitation

A hosted frontend does not move Ollama, PowerShell, memory, browser automation,
Whisper, XTTS, or Applio off the local machine. A browser opened on another
device resolves `127.0.0.1` to that other device, so it cannot use this companion
without a separately designed authenticated tunnel or local bridge.

Even on the Jarvis machine, a hosted HTTPS origin may be subject to browser
Private Network Access or mixed-content policy. Add the exact hosted origin to
`JARVIS_WEB_ORIGINS` and verify the target browser before relying on the hosted
deployment. Do not bind the companion to `0.0.0.0` as a workaround.

## Security Boundary

The interpreter route can execute PowerShell on the Jarvis machine. The web
flow adds an explicit, short-lived, single-use command confirmation, and
`bigbrain/safety.py` runs before approval. Those checks are a denylist, not a
sandbox.

- Keep the companion on `127.0.0.1`.
- Run Jarvis as a non-administrator.
- Read every proposed command before approving it.
- Do not expose the interpreter or bearer token to untrusted users.
- Treat browser automation as access to live sites and local browser state.

## Common Checks

```powershell
# Companion health; no token is required for this minimal endpoint.
Invoke-RestMethod http://127.0.0.1:7040/api/health

# Confirm installed models without downloading anything.
ollama list

# Frontend verification.
Set-Location C:\AI\ProjectJarvis\web
npm run lint
npm test
```

If pairing fails, compare the browser address exactly with the origins printed
by the companion. If Voice or Hybrid mode fails, check ports `7020`, `7030`, and
`6969` and confirm microphone permission in the browser.
