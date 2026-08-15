from __future__ import annotations

import io
import json
import wave


def make_pcm_wav(
    *,
    duration_s: float = 0.05,
    sample_rate: int = 16_000,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    frame_count = max(1, int(duration_s * sample_rate))
    frame_bytes = b"\x00" * frame_count * channels * sample_width
    output = io.BytesIO()

    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(sample_width)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(frame_bytes)

    return output.getvalue()


def parse_sse(payload: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    normalized = payload.replace("\r\n", "\n").strip()

    if not normalized:
        return events

    for block in normalized.split("\n\n"):
        event_name = "message"
        data_lines: list[str] = []

        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].lstrip())

        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))

    return events
