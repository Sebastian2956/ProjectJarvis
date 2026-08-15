# bigbrain/stt_server.py

import io
import json
import os
import tempfile
import threading
import time
import wave
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import sounddevice as sd
import soundfile as sf
from faster_whisper import WhisperModel


HOST = "127.0.0.1"
PORT = 7020

PROJECT_ROOT = r"C:\AI\ProjectJarvis"
AUDIO_PATH = rf"{PROJECT_ROOT}\audio\mic_input.wav"
WHISPER_MODEL_PATH = rf"{PROJECT_ROOT}\models\whisper"

SAMPLE_RATE = 16000
DEFAULT_DURATION = 8
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_UPLOAD_SECONDS = 60

TRANSCRIPTION_LOCK = threading.Lock()


print("Loading Whisper model once...")
model = WhisperModel(
    "large-v3",
    device="cuda",
    compute_type="float16",
    download_root=WHISPER_MODEL_PATH
)
print("Whisper model loaded.")


def validate_uploaded_wav(payload: bytes):
    if len(payload) < 44 or payload[:4] != b"RIFF" or payload[8:12] != b"WAVE":
        raise ValueError("Audio must be a valid RIFF/WAVE file.")

    try:
        with wave.open(io.BytesIO(payload), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            sample_rate = wav_file.getframerate()
            frame_count = wav_file.getnframes()
            compression = wav_file.getcomptype()
            frames = wav_file.readframes(frame_count)
    except (EOFError, wave.Error) as exc:
        raise ValueError(
            "Audio must be an uncompressed 16-bit PCM WAV file."
        ) from exc

    if compression != "NONE" or channels != 1 or sample_width != 2:
        raise ValueError("Audio must be mono, uncompressed, 16-bit PCM WAV.")

    if sample_rate != SAMPLE_RATE:
        raise ValueError(f"Audio must use a {SAMPLE_RATE} Hz sample rate.")

    expected_bytes = frame_count * channels * sample_width

    if frame_count <= 0 or len(frames) != expected_bytes:
        raise ValueError("The WAV audio is empty or truncated.")

    duration = frame_count / sample_rate

    if duration > MAX_UPLOAD_SECONDS:
        raise ValueError(
            f"WAV audio must be no longer than {MAX_UPLOAD_SECONDS} seconds."
        )

    return duration


def transcribe_audio(audio_path: str):
    with TRANSCRIPTION_LOCK:
        segments, info = model.transcribe(
            audio_path,
            vad_filter=True,
        )
        text = " ".join(
            segment.text.strip()
            for segment in segments
            if segment.text.strip()
        ).strip()

    return text, info.language


class STTHandler(BaseHTTPRequestHandler):

    def _send_json(self, data, status=200):
        response = json.dumps(data).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def _read_json(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8")

        if not body:
            return {}

        return json.loads(body)

    def _handle_listen(self, request_start):
        data = self._read_json()
        duration = float(data.get("duration", DEFAULT_DURATION))

        print(f"Recording for {duration} seconds...")

        record_start = time.perf_counter()
        audio = sd.rec(
            int(duration * SAMPLE_RATE),
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
        )

        sd.wait()
        record_end = time.perf_counter()

        write_start = time.perf_counter()
        sf.write(AUDIO_PATH, audio, SAMPLE_RATE)
        write_end = time.perf_counter()

        print("Transcribing...")

        transcribe_start = time.perf_counter()
        text, language = transcribe_audio(AUDIO_PATH)
        transcribe_end = time.perf_counter()

        print(f"Heard: {text}")

        self._send_json({
            "ok": True,
            "text": text,
            "language": language,
            "timings": {
                "record_s": record_end - record_start,
                "write_s": write_end - write_start,
                "transcribe_s": transcribe_end - transcribe_start,
                "total_s": time.perf_counter() - request_start,
            },
        })

    def _handle_transcribe(self, request_start):
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0]

        if content_type.lower() not in {"audio/wav", "audio/x-wav"}:
            self._send_json({
                "ok": False,
                "error": "Content-Type must be audio/wav.",
            }, status=415)
            return

        content_length = self.headers.get("Content-Length")

        if content_length is None:
            self._send_json({
                "ok": False,
                "error": "Content-Length is required.",
            }, status=411)
            return

        try:
            content_length = int(content_length)
        except ValueError:
            self._send_json({
                "ok": False,
                "error": "Content-Length must be a valid integer.",
            }, status=400)
            return

        if content_length <= 0:
            self._send_json({
                "ok": False,
                "error": "No WAV audio was provided.",
            }, status=400)
            return

        if content_length > MAX_UPLOAD_BYTES:
            self._send_json({
                "ok": False,
                "error": f"WAV audio must be no larger than {MAX_UPLOAD_BYTES} bytes.",
            }, status=413)
            return

        payload = self.rfile.read(content_length)

        if len(payload) != content_length:
            self._send_json({
                "ok": False,
                "error": "The WAV upload was truncated.",
            }, status=400)
            return

        try:
            duration = validate_uploaded_wav(payload)
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)
            return

        audio_dir = os.path.dirname(AUDIO_PATH)
        os.makedirs(audio_dir, exist_ok=True)
        temp_path = None

        try:
            write_start = time.perf_counter()

            with tempfile.NamedTemporaryFile(
                mode="wb",
                suffix=".wav",
                prefix="jarvis_web_stt_",
                dir=audio_dir,
                delete=False,
            ) as temp_file:
                temp_file.write(payload)
                temp_path = temp_file.name

            write_end = time.perf_counter()
            transcribe_start = time.perf_counter()
            text, language = transcribe_audio(temp_path)
            transcribe_end = time.perf_counter()

            print(f"Heard from uploaded audio: {text}")

            self._send_json({
                "ok": True,
                "text": text,
                "language": language,
                "timings": {
                    "upload_write_s": write_end - write_start,
                    "transcribe_s": transcribe_end - transcribe_start,
                    "duration_s": duration,
                    "total_s": time.perf_counter() - request_start,
                },
            })
        finally:
            if temp_path:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    def do_POST(self):
        try:
            request_start = time.perf_counter()

            if self.path == "/listen":
                self._handle_listen(request_start)
                return

            if self.path == "/transcribe":
                self._handle_transcribe(request_start)
                return

            self._send_json({
                "ok": False,
                "error": f"Unknown path: {self.path}",
            }, status=404)

        except Exception as e:
            self._send_json({
                "ok": False,
                "error": str(e)
            }, status=500)

    def log_message(self, format, *args):
        return


def main():
    print(f"STT server online at http://{HOST}:{PORT}")
    server = ThreadingHTTPServer((HOST, PORT), STTHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
