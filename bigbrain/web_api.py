from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from jarvis_core import stream_voice_response
from web_runtime import (
    APPROVAL_TTL_SECONDS,
    BROWSER_LOCK,
    MAX_STT_BYTES,
    MAX_TTS_TEXT_LENGTH,
    ApprovalStore,
    ModelCatalog,
    SessionStore,
    WebRuntimeError,
    execute_confirmed_command,
    get_service_status,
    synthesize_wav,
    transcribe_wav,
)


HOST = "127.0.0.1"
PORT = 7040
MAX_JSON_BYTES = 64 * 1024
MAX_MESSAGE_LENGTH = 12_000
MAX_SESSION_ID_LENGTH = 128
MAX_MODEL_NAME_LENGTH = 200
MAX_APPROVAL_ID_LENGTH = 128
MAX_TTS_SEQUENCE = 1_000_000

DEFAULT_ORIGINS = (
    "http://127.0.0.1:3000",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
)
ALLOWED_METHODS = {"GET", "POST", "DELETE", "OPTIONS"}
ALLOWED_REQUEST_HEADERS = {"authorization", "content-type"}


def _load_allowed_origins():
    configured = os.getenv("JARVIS_WEB_ORIGINS", "").strip()
    origins = configured.split(",") if configured else DEFAULT_ORIGINS
    normalized = {origin.strip().rstrip("/") for origin in origins if origin.strip()}

    if "*" in normalized:
        raise RuntimeError("JARVIS_WEB_ORIGINS must contain exact origins, not '*'.")

    if not normalized:
        raise RuntimeError("JARVIS_WEB_ORIGINS must contain at least one origin.")

    for origin in normalized:
        parsed = urlsplit(origin)

        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
        ):
            raise RuntimeError(f"Invalid web origin: {origin}")

    return frozenset(normalized)


ALLOWED_ORIGINS = _load_allowed_origins()
CONFIGURED_WEB_TOKEN = os.getenv("JARVIS_WEB_TOKEN", "").strip()

if CONFIGURED_WEB_TOKEN and len(CONFIGURED_WEB_TOKEN) < 32:
    raise RuntimeError("JARVIS_WEB_TOKEN must be at least 32 characters.")

WEB_TOKEN = CONFIGURED_WEB_TOKEN or secrets.token_urlsafe(32)
WEB_TOKEN_WAS_GENERATED = not bool(CONFIGURED_WEB_TOKEN)

SESSIONS = SessionStore()
APPROVALS = ApprovalStore()
MODELS = ModelCatalog()
GENERATION_SEMAPHORE = asyncio.Semaphore(2)


def _headers_from_scope(scope):
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }


def _error_response(code: str, message: str, status_code: int):
    return JSONResponse(
        {
            "ok": False,
            "error": {
                "code": code,
                "message": message,
            },
        },
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class BearerAuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        if method == "OPTIONS" or path == "/api/health":
            await self.app(scope, receive, send)
            return

        authorization = _headers_from_scope(scope).get("authorization", "")
        expected = f"Bearer {WEB_TOKEN}"

        if not secrets.compare_digest(authorization, expected):
            response = _error_response(
                "unauthorized",
                "A valid local bearer token is required.",
                status_code=401,
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


class ExactOriginMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = _headers_from_scope(scope)
        origin = request_headers.get("origin")
        method = scope.get("method", "GET").upper()

        if origin and origin not in ALLOWED_ORIGINS:
            response = _error_response(
                "origin_not_allowed",
                "This web origin is not allowed to access the local companion.",
                status_code=403,
            )
            await response(scope, receive, send)
            return

        if method == "OPTIONS":
            await self._handle_preflight(
                scope,
                receive,
                send,
                request_headers,
                origin,
            )
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                response_headers = list(message.get("headers", []))
                response_headers.extend([
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ])

                if origin:
                    response_headers.extend([
                        (b"access-control-allow-origin", origin.encode("latin-1")),
                        (b"access-control-expose-headers", b"x-jarvis-sequence"),
                        (b"vary", b"Origin"),
                    ])

                message["headers"] = response_headers

            await send(message)

        await self.app(scope, receive, send_with_headers)

    async def _handle_preflight(
        self,
        scope,
        receive,
        send,
        request_headers,
        origin,
    ):
        if not origin:
            response = _error_response(
                "origin_required",
                "CORS preflight requests must include an Origin header.",
                status_code=400,
            )
            await response(scope, receive, send)
            return

        requested_method = request_headers.get(
            "access-control-request-method",
            "",
        ).upper()

        if requested_method not in ALLOWED_METHODS:
            response = _error_response(
                "method_not_allowed",
                "The requested CORS method is not allowed.",
                status_code=405,
            )
            await response(scope, receive, send)
            return

        requested_headers = {
            header.strip().lower()
            for header in request_headers.get(
                "access-control-request-headers",
                "",
            ).split(",")
            if header.strip()
        }

        if not requested_headers.issubset(ALLOWED_REQUEST_HEADERS):
            response = _error_response(
                "headers_not_allowed",
                "The CORS request includes headers that are not allowed.",
                status_code=400,
            )
            await response(scope, receive, send)
            return

        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": ", ".join(sorted(ALLOWED_METHODS)),
            "Access-Control-Allow-Headers": ", ".join(
                sorted(ALLOWED_REQUEST_HEADERS)
            ),
            "Access-Control-Max-Age": "600",
            "Cache-Control": "no-store",
            "Vary": "Origin",
        }

        if (
            request_headers.get("access-control-request-private-network", "")
            .strip()
            .lower()
            == "true"
        ):
            headers["Access-Control-Allow-Private-Network"] = "true"

        response = Response(status_code=204, headers=headers)
        await response(scope, receive, send)


async def _runtime_error_handler(_request: Request, exc: WebRuntimeError):
    return _error_response(exc.code, exc.message, exc.status_code)


async def _read_limited_body(request: Request, limit: int):
    content_length = request.headers.get("content-length")

    if content_length:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise WebRuntimeError(
                "invalid_content_length",
                "Content-Length must be a valid integer.",
            ) from exc

        if declared_length < 0:
            raise WebRuntimeError(
                "invalid_content_length",
                "Content-Length cannot be negative.",
            )

        if declared_length > limit:
            raise WebRuntimeError(
                "request_too_large",
                f"The request body exceeds the {limit}-byte limit.",
                status_code=413,
            )

    body = bytearray()

    async for chunk in request.stream():
        body.extend(chunk)

        if len(body) > limit:
            raise WebRuntimeError(
                "request_too_large",
                f"The request body exceeds the {limit}-byte limit.",
                status_code=413,
            )

    return bytes(body)


async def _read_json(request: Request):
    content_type = request.headers.get("content-type", "").split(";", 1)[0]

    if content_type.lower() != "application/json":
        raise WebRuntimeError(
            "unsupported_media_type",
            "This endpoint requires application/json.",
            status_code=415,
        )

    body = await _read_limited_body(request, MAX_JSON_BYTES)

    try:
        data = json.loads(body.decode("utf-8")) if body else {}
    except (UnicodeDecodeError, ValueError) as exc:
        raise WebRuntimeError("invalid_json", "The JSON body is invalid.") from exc

    if not isinstance(data, dict):
        raise WebRuntimeError("invalid_json", "The JSON body must be an object.")

    return data


def _required_string(
    data: dict,
    field: str,
    *,
    max_length: int,
    display_name: str | None = None,
):
    value = data.get(field)
    label = display_name or field

    if not isinstance(value, str) or not value.strip():
        raise WebRuntimeError(
            f"{field}_required",
            f"{label} is required.",
        )

    value = value.strip()

    if len(value) > max_length:
        raise WebRuntimeError(
            f"{field}_too_long",
            f"{label} must be {max_length} characters or fewer.",
            status_code=413,
        )

    return value


def _sse(event: str, data: dict):
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


def _next_event(iterator):
    try:
        return True, next(iterator)
    except StopIteration:
        return False, None


def _consume_worker_exception(task):
    try:
        task.exception()
    except BaseException:
        pass


def _release_after_abandoned_worker(
    task,
    session_id: str,
    generation_semaphore,
):
    _consume_worker_exception(task)
    SESSIONS.end_chat(session_id)
    generation_semaphore.release()


async def health(_request: Request):
    return JSONResponse({"ok": True})


async def status(_request: Request):
    services = await asyncio.to_thread(get_service_status)
    return JSONResponse({
        "ok": True,
        "ready": all(service["ready"] for service in services.values()),
        "services": services,
    })


async def models(_request: Request):
    installed = await asyncio.to_thread(MODELS.list)
    return JSONResponse({
        "models": [
            {
                "name": name,
                "selected": name == MODELS.default_model,
            }
            for name in installed
        ],
    })


async def create_session(_request: Request):
    session = SESSIONS.create()
    return JSONResponse(
        {
            "session_id": session.session_id,
            "expires_in_s": SESSIONS.ttl_seconds,
        },
        status_code=201,
    )


async def delete_session(request: Request):
    session_id = request.path_params["session_id"]

    if len(session_id) > MAX_SESSION_ID_LENGTH:
        raise WebRuntimeError("session_not_found", "The session was not found.", 404)

    SESSIONS.delete(session_id)
    APPROVALS.delete_for_session(session_id)
    return Response(status_code=204)


async def chat(request: Request):
    data = await _read_json(request)
    session_id = _required_string(
        data,
        "session_id",
        max_length=MAX_SESSION_ID_LENGTH,
        display_name="Session ID",
    )
    message = _required_string(
        data,
        "message",
        max_length=MAX_MESSAGE_LENGTH,
        display_name="Message",
    )
    requested_model = _required_string(
        data,
        "model",
        max_length=MAX_MODEL_NAME_LENGTH,
        display_name="Response model",
    )
    response_model = await asyncio.to_thread(MODELS.validate, requested_model)
    session = SESSIONS.begin_chat(session_id)

    async def event_stream() -> AsyncIterator[str]:
        sentence_sequence = 0
        pending_next = None
        generation_semaphore = GENERATION_SEMAPHORE
        permit_acquired = False
        release_deferred = False

        try:
            yield _sse("state", {"state": "thinking"})

            await generation_semaphore.acquire()
            permit_acquired = True
            iterator = iter(stream_voice_response(
                message,
                response_model=response_model,
                history=session.history,
                require_command_confirmation=True,
                browser_lock=BROWSER_LOCK,
            ))

            while True:
                pending_next = asyncio.create_task(
                    asyncio.to_thread(_next_event, iterator)
                )
                has_event, event = await asyncio.shield(pending_next)
                pending_next = None

                if not has_event:
                    break

                event_type = event.get("type")

                if event_type == "sentence":
                    yield _sse("sentence", {
                        "sequence": sentence_sequence,
                        "text": event.get("text", ""),
                    })
                    sentence_sequence += 1
                    continue

                if event_type == "command_confirmation":
                    approval = APPROVALS.create(
                        session_id,
                        event.get("command", ""),
                    )
                    yield _sse("command_confirmation", {
                        "approval_id": approval.approval_id,
                        "command": approval.command,
                        "expires_at": approval.expires_at_epoch,
                        "expires_in_s": APPROVAL_TTL_SECONDS,
                    })
                    continue

                if event_type == "done":
                    yield _sse("done", {
                        "route": event.get("route"),
                        "text": event.get("text", ""),
                        "timings": event.get("timings", {}),
                    })
                    continue

                if event_type == "error":
                    yield _sse("state", {"state": "error"})
                    yield _sse("error", {
                        "code": event.get("code", "generation_failed"),
                        "message": event.get(
                            "message",
                            "The response could not be generated.",
                        ),
                    })

        except asyncio.CancelledError:
            if (
                permit_acquired
                and pending_next is not None
                and not pending_next.done()
            ):
                release_deferred = True
                pending_next.add_done_callback(
                    lambda task: _release_after_abandoned_worker(
                        task,
                        session_id,
                        generation_semaphore,
                    )
                )
            elif pending_next is not None:
                _consume_worker_exception(pending_next)

            raise
        except WebRuntimeError as exc:
            yield _sse("state", {"state": "error"})
            yield _sse("error", {"code": exc.code, "message": exc.message})
        except Exception:
            yield _sse("state", {"state": "error"})
            yield _sse("error", {
                "code": "generation_failed",
                "message": "Jarvis could not complete the response.",
            })
        finally:
            if not release_deferred:
                SESSIONS.end_chat(session_id)

                if permit_acquired:
                    generation_semaphore.release()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def stt(request: Request):
    content_type = request.headers.get("content-type", "").split(";", 1)[0]

    if content_type.lower() not in {"audio/wav", "audio/x-wav"}:
        raise WebRuntimeError(
            "unsupported_media_type",
            "Speech input must be sent as audio/wav.",
            status_code=415,
        )

    payload = await _read_limited_body(request, MAX_STT_BYTES)
    result = await asyncio.to_thread(transcribe_wav, payload)
    return JSONResponse(result)


async def tts(request: Request):
    data = await _read_json(request)
    session_id = _required_string(
        data,
        "session_id",
        max_length=MAX_SESSION_ID_LENGTH,
        display_name="Session ID",
    )
    text = _required_string(
        data,
        "text",
        max_length=MAX_TTS_TEXT_LENGTH,
        display_name="Speech text",
    )
    sequence = data.get("sequence", 0)

    if (
        isinstance(sequence, bool)
        or not isinstance(sequence, int)
        or sequence < 0
        or sequence > MAX_TTS_SEQUENCE
    ):
        raise WebRuntimeError(
            "invalid_sequence",
            f"Sequence must be an integer from 0 to {MAX_TTS_SEQUENCE}.",
        )

    SESSIONS.get(session_id)
    audio, duration_seconds = await asyncio.to_thread(synthesize_wav, text)
    headers = {
        "Cache-Control": "no-store",
        "X-Jarvis-Sequence": str(sequence),
    }

    if duration_seconds is not None:
        headers["X-Jarvis-Synthesis-Seconds"] = f"{duration_seconds:.3f}"

    return Response(audio, media_type="audio/wav", headers=headers)


async def execute_command(request: Request):
    approval_id = request.path_params["approval_id"]

    if len(approval_id) > MAX_APPROVAL_ID_LENGTH:
        raise WebRuntimeError(
            "approval_not_found",
            "The command approval was not found.",
            status_code=404,
        )

    data = await _read_json(request)
    session_id = _required_string(
        data,
        "session_id",
        max_length=MAX_SESSION_ID_LENGTH,
        display_name="Session ID",
    )
    SESSIONS.get(session_id)
    approval = APPROVALS.consume(approval_id, session_id)
    output = await asyncio.to_thread(execute_confirmed_command, approval.command)
    history_output = output[:8_000]
    SESSIONS.append_assistant_message(
        session_id,
        f"Command executed: {approval.command}\n\nOutput:\n{history_output}",
    )
    return JSONResponse({
        "ok": True,
        "command": approval.command,
        "output": output,
    })


routes = [
    Route("/api/health", health, methods=["GET"]),
    Route("/api/status", status, methods=["GET"]),
    Route("/api/models", models, methods=["GET"]),
    Route("/api/sessions", create_session, methods=["POST"]),
    Route("/api/sessions/{session_id}", delete_session, methods=["DELETE"]),
    Route("/api/chat", chat, methods=["POST"]),
    Route("/api/stt", stt, methods=["POST"]),
    Route("/api/tts", tts, methods=["POST"]),
    Route(
        "/api/commands/{approval_id}/execute",
        execute_command,
        methods=["POST"],
    ),
]

starlette_app = Starlette(
    routes=routes,
    exception_handlers={WebRuntimeError: _runtime_error_handler},
)
app = ExactOriginMiddleware(BearerAuthMiddleware(starlette_app))


def main():
    token_source = "generated for this launch" if WEB_TOKEN_WAS_GENERATED else "configured"
    print(f"Jarvis web companion online at http://{HOST}:{PORT}")
    print(f"Local bearer token ({token_source}): {WEB_TOKEN}")
    print("Allowed web origins:")

    for origin in sorted(ALLOWED_ORIGINS):
        print(f"  {origin}")

    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        access_log=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
