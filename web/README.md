# Project Jarvis Web

Browser interface for the local Project Jarvis companion. The frontend keeps
Ollama, memory, speech services, web search, and command execution on the
Jarvis host and communicates with the loopback companion on port `7040`.

## Requirements

- Node.js `>=22.13.0`
- The Project Jarvis Python environments installed at the repository root
- Locally installed Ollama models

## Development

Start the Jarvis services from the repository root:

```powershell
.\scripts\start_jarvis.ps1 -Mode Web
```

In another terminal, start the frontend:

```powershell
cd web
npm install
npm run dev
```

Open the exact origin allowed by the companion, normally
`http://localhost:3000`. Pair the interface with the bearer token printed by
the companion at startup. The token is retained in browser `sessionStorage`
and is not included in the deployed bundle or URL.

## Validation

```powershell
npm run lint
npm test
npm run build
```

## Local Boundary

The frontend calls `http://127.0.0.1:7040`. A hosted origin must be added to
`JARVIS_WEB_ORIGINS` before it can reach the companion. Browser private-network
policy can still block a hosted page from reaching loopback, so verify the
deployed origin in the target browser before relying on remote access.

The frontend never installs, downloads, creates, or removes Ollama models. The
response-model menu contains only models reported by the local companion.
