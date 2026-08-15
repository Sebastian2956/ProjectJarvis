from __future__ import annotations

import io
import secrets
import socket
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

import requests

from config import OLLAMA_MODEL_GENERAL, STT_SERVER_URL, TTS_SERVER_URL
from context import add_message
from models import list_installed_models
from safety import is_safe_command
from tools import TOOLS, bound_interpreter_output
from voice_client import clean_text_for_speech


MAX_SESSION_MESSAGES = 50
SESSION_TTL_SECONDS = 12 * 60 * 60
APPROVAL_TTL_SECONDS = 60
MODEL_CACHE_SECONDS = 5
MAX_STT_BYTES = 16 * 1024 * 1024
MAX_STT_SECONDS = 60
MAX_TTS_TEXT_LENGTH = 1_000

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TTS_STREAM_DIR = (PROJECT_ROOT / "audio" / "stream").resolve()

BROWSER_LOCK = threading.Lock()
COMMAND_LOCK = threading.Lock()


class WebRuntimeError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class WebSession:
    session_id: str
    history: list[dict[str, str]] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)
    last_used_at: float = field(default_factory=time.monotonic)
    busy: bool = False


class SessionStore:
    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._sessions: dict[str, WebSession] = {}
        self._lock = threading.RLock()

    def _purge_expired_locked(self):
        now = time.monotonic()
        expired = [
            session_id
            for session_id, session in self._sessions.items()
            if not session.busy and now - session.last_used_at > self.ttl_seconds
        ]

        for session_id in expired:
            del self._sessions[session_id]

    def create(self):
        with self._lock:
            self._purge_expired_locked()
            session = WebSession(session_id=secrets.token_urlsafe(24))
            self._sessions[session.session_id] = session
            return session

    def get(self, session_id: str, *, touch: bool = True):
        with self._lock:
            self._purge_expired_locked()
            session = self._sessions.get(session_id)

            if session is None:
                raise WebRuntimeError(
                    "session_not_found",
                    "The session does not exist or has expired.",
                    status_code=404,
                )

            if touch:
                session.last_used_at = time.monotonic()

            return session

    def begin_chat(self, session_id: str):
        with self._lock:
            session = self.get(session_id)

            if session.busy:
                raise WebRuntimeError(
                    "session_busy",
                    "This session already has a response in progress.",
                    status_code=409,
                )

            session.busy = True
            return session

    def end_chat(self, session_id: str):
        with self._lock:
            session = self._sessions.get(session_id)

            if session is not None:
                session.busy = False
                session.last_used_at = time.monotonic()

    def append_assistant_message(self, session_id: str, content: str):
        with self._lock:
            session = self.get(session_id)
            add_message(
                "assistant",
                content,
                history=session.history,
                max_messages=MAX_SESSION_MESSAGES,
            )

    def delete(self, session_id: str):
        with self._lock:
            session = self.get(session_id, touch=False)

            if session.busy:
                raise WebRuntimeError(
                    "session_busy",
                    "Wait for the active response before clearing this session.",
                    status_code=409,
                )

            del self._sessions[session_id]


@dataclass(frozen=True)
class CommandApproval:
    approval_id: str
    session_id: str
    command: str
    expires_at_monotonic: float
    expires_at_epoch: float


class ApprovalStore:
    def __init__(self, ttl_seconds: int = APPROVAL_TTL_SECONDS):
        self.ttl_seconds = ttl_seconds
        self._approvals: dict[str, CommandApproval] = {}
        self._lock = threading.Lock()

    def _purge_expired_locked(self):
        now = time.monotonic()
        expired = [
            approval_id
            for approval_id, approval in self._approvals.items()
            if approval.expires_at_monotonic <= now
        ]

        for approval_id in expired:
            del self._approvals[approval_id]

    def create(self, session_id: str, command: str):
        if not is_safe_command(command):
            raise WebRuntimeError(
                "command_blocked",
                "The command did not pass the command safety checks.",
                status_code=403,
            )

        with self._lock:
            self._purge_expired_locked()
            approval = CommandApproval(
                approval_id=secrets.token_urlsafe(24),
                session_id=session_id,
                command=command,
                expires_at_monotonic=time.monotonic() + self.ttl_seconds,
                expires_at_epoch=time.time() + self.ttl_seconds,
            )
            self._approvals[approval.approval_id] = approval
            return approval

    def consume(self, approval_id: str, session_id: str):
        with self._lock:
            approval = self._approvals.get(approval_id)

            if approval is None:
                raise WebRuntimeError(
                    "approval_not_found",
                    "The command approval is invalid or has already been used.",
                    status_code=404,
                )

            if approval.session_id != session_id:
                raise WebRuntimeError(
                    "approval_session_mismatch",
                    "The command approval does not belong to this session.",
                    status_code=403,
                )

            if approval.expires_at_monotonic <= time.monotonic():
                del self._approvals[approval_id]
                raise WebRuntimeError(
                    "approval_expired",
                    "The command approval expired. Ask Jarvis to prepare it again.",
                    status_code=410,
                )

            del self._approvals[approval_id]
            return approval

    def delete_for_session(self, session_id: str):
        with self._lock:
            matching = [
                approval_id
                for approval_id, approval in self._approvals.items()
                if approval.session_id == session_id
            ]

            for approval_id in matching:
                del self._approvals[approval_id]


class ModelCatalog:
    def __init__(self, cache_seconds: int = MODEL_CACHE_SECONDS):
        self.cache_seconds = cache_seconds
        self._models: list[str] = []
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    def list(self, *, force: bool = False):
        with self._lock:
            now = time.monotonic()

            if force or now - self._loaded_at >= self.cache_seconds:
                try:
                    self._models = list_installed_models()
                except Exception as exc:
                    raise WebRuntimeError(
                        "ollama_unavailable",
                        "Could not read the locally installed Ollama models.",
                        status_code=503,
                    ) from exc

                self._loaded_at = now

            return list(self._models)

    def validate(self, model: str):
        if not isinstance(model, str) or not model.strip():
            raise WebRuntimeError(
                "model_required",
                "Choose an installed response model.",
            )

        model = model.strip()

        if model not in self.list():
            raise WebRuntimeError(
                "model_not_installed",
                f"The model '{model}' is not installed locally.",
            )

        return model

    @property
    def default_model(self):
        return OLLAMA_MODEL_GENERAL


def _check_tcp_port(port: int, timeout: float = 0.5):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def get_service_status():
    ports = {
        "ollama": 11434,
        "memory": 7010,
        "stt": 7020,
        "tts": 7030,
        "applio": 6969,
    }

    return {
        name: {"ready": _check_tcp_port(port)}
        for name, port in ports.items()
    }


def validate_input_wav(payload: bytes):
    if not payload:
        raise WebRuntimeError("empty_audio", "No WAV audio was provided.")

    if len(payload) > MAX_STT_BYTES:
        raise WebRuntimeError(
            "audio_too_large",
            f"WAV audio must be no larger than {MAX_STT_BYTES} bytes.",
            status_code=413,
        )

    if len(payload) < 44 or payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
        raise WebRuntimeError(
            "invalid_wav",
            "Audio must be a valid RIFF/WAVE file.",
        )

    try:
        with wave.open(io.BytesIO(payload), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            sample_rate = wav_file.getframerate()
            frame_count = wav_file.getnframes()
            compression = wav_file.getcomptype()
            frames = wav_file.readframes(frame_count)
    except (EOFError, wave.Error) as exc:
        raise WebRuntimeError(
            "invalid_wav",
            "Audio must be an uncompressed 16-bit PCM WAV file.",
        ) from exc

    if compression != "NONE" or channels != 1 or sample_width != 2:
        raise WebRuntimeError(
            "unsupported_wav_format",
            "Audio must be mono, uncompressed, 16-bit PCM WAV.",
        )

    if sample_rate != 16_000:
        raise WebRuntimeError(
            "unsupported_sample_rate",
            "Audio must use a 16 kHz sample rate.",
        )

    expected_frame_bytes = frame_count * channels * sample_width

    if frame_count <= 0 or len(frames) != expected_frame_bytes:
        raise WebRuntimeError(
            "invalid_wav",
            "The WAV audio is empty or truncated.",
        )

    duration_seconds = frame_count / sample_rate

    if duration_seconds > MAX_STT_SECONDS:
        raise WebRuntimeError(
            "audio_too_long",
            f"WAV audio must be no longer than {MAX_STT_SECONDS} seconds.",
            status_code=413,
        )

    return {
        "channels": channels,
        "sample_width": sample_width,
        "sample_rate": sample_rate,
        "frame_count": frame_count,
        "duration_s": duration_seconds,
    }


def transcribe_wav(payload: bytes):
    validate_input_wav(payload)

    try:
        response = requests.post(
            f"{STT_SERVER_URL}/transcribe",
            data=payload,
            headers={"Content-Type": "audio/wav"},
            timeout=(5, 180),
        )
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise WebRuntimeError(
            "stt_unavailable",
            "The speech-to-text service is unavailable.",
            status_code=503,
        ) from exc

    if response.status_code >= 400 or not data.get("ok"):
        raise WebRuntimeError(
            "transcription_failed",
            data.get("error", "Speech transcription failed."),
            status_code=502,
        )

    return {
        "text": str(data.get("text", "")).strip(),
        "language": data.get("language"),
        "timings": data.get("timings", {}),
    }


def _post_tts(path: str, payload: dict, timeout: float):
    try:
        response = requests.post(
            f"{TTS_SERVER_URL}{path}",
            json=payload,
            timeout=(5, timeout),
        )
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise WebRuntimeError(
            "tts_unavailable",
            "The text-to-speech service is unavailable.",
            status_code=503,
        ) from exc

    if response.status_code >= 400 or not data.get("ok"):
        raise WebRuntimeError(
            "tts_failed",
            data.get("error", "Speech synthesis failed."),
            status_code=502,
        )

    return data


def _cleanup_tts_utterance(utterance_id: str):
    if not utterance_id:
        return

    try:
        requests.post(
            f"{TTS_SERVER_URL}/utterance/cleanup",
            json={"utterance_id": utterance_id},
            timeout=(2, 10),
        )
    except requests.RequestException:
        pass


def _validated_tts_path(raw_path: str, utterance_id: str):
    if not isinstance(raw_path, str) or not raw_path:
        raise WebRuntimeError(
            "tts_invalid_output",
            "The text-to-speech service returned no audio path.",
            status_code=502,
        )

    resolved = Path(raw_path).resolve()
    expected_prefix = utterance_id.replace("-", "")

    if (
        not resolved.is_relative_to(TTS_STREAM_DIR)
        or resolved.suffix.lower() != ".wav"
        or not resolved.name.startswith(expected_prefix)
    ):
        raise WebRuntimeError(
            "tts_invalid_output",
            "The text-to-speech service returned an unexpected audio path.",
            status_code=502,
        )

    return resolved


def _validate_output_wav(payload: bytes):
    try:
        with wave.open(io.BytesIO(payload), "rb") as wav_file:
            if wav_file.getnframes() <= 0 or wav_file.getframerate() <= 0:
                raise wave.Error("empty WAV")
    except (EOFError, wave.Error) as exc:
        raise WebRuntimeError(
            "tts_invalid_output",
            "The text-to-speech service returned invalid WAV audio.",
            status_code=502,
        ) from exc


def synthesize_wav(text: str):
    if not isinstance(text, str) or not text.strip():
        raise WebRuntimeError("text_required", "No text was provided for speech.")

    cleaned_text = clean_text_for_speech(text)

    if not cleaned_text:
        raise WebRuntimeError(
            "text_required",
            "The response contains no speakable text.",
        )

    if len(cleaned_text) > MAX_TTS_TEXT_LENGTH:
        raise WebRuntimeError(
            "text_too_long",
            f"Speech text must be {MAX_TTS_TEXT_LENGTH} characters or fewer.",
            status_code=413,
        )

    utterance_id = ""
    generated_paths = []

    try:
        start_data = _post_tts(
            "/utterance/start",
            {
                "play_audio": False,
                "ephemeral": True,
            },
            timeout=30,
        )
        utterance_id = str(start_data.get("utterance_id", "")).strip()

        if not utterance_id:
            raise WebRuntimeError(
                "tts_invalid_output",
                "The text-to-speech service did not create an utterance.",
                status_code=502,
            )

        _post_tts(
            "/utterance/chunk",
            {
                "utterance_id": utterance_id,
                "sequence": 0,
                "text": cleaned_text,
            },
            timeout=30,
        )
        finish_data = _post_tts(
            "/utterance/finish",
            {
                "utterance_id": utterance_id,
                "wait": True,
                "timeout": 300,
            },
            timeout=310,
        )

        utterance = finish_data.get("utterance", {})
        chunks = utterance.get("chunks", [])

        if len(chunks) != 1 or chunks[0].get("status") != "played":
            error = chunks[0].get("error") if chunks else None
            raise WebRuntimeError(
                "tts_failed",
                error or "The text-to-speech service did not finish the audio.",
                status_code=502,
            )

        final_path = _validated_tts_path(
            chunks[0].get("audio_path"),
            utterance_id,
        )
        xtts_path = _validated_tts_path(
            chunks[0].get("xtts_path"),
            utterance_id,
        )
        generated_paths.extend((final_path, xtts_path))

        try:
            audio = final_path.read_bytes()
        except OSError as exc:
            raise WebRuntimeError(
                "tts_invalid_output",
                "The synthesized WAV file could not be read.",
                status_code=502,
            ) from exc

        _validate_output_wav(audio)
        return audio, utterance.get("total_s")

    finally:
        for path in generated_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

        _cleanup_tts_utterance(utterance_id)


def execute_confirmed_command(command: str):
    if not is_safe_command(command):
        raise WebRuntimeError(
            "command_blocked",
            "The command no longer passes the command safety checks.",
            status_code=403,
        )

    with COMMAND_LOCK:
        output = TOOLS["interpreter"](command)

    output = bound_interpreter_output(output)

    if output.lstrip().startswith("[INTERPRETER BLOCKED]"):
        raise WebRuntimeError(
            "command_blocked",
            "The command was blocked by the command safety checks.",
            status_code=403,
        )

    return output
