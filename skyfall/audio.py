"""Microphone audio capture (WAV 16kHz mono) and optional Faster-Whisper STT client."""

from __future__ import annotations

import io
import threading
import wave
from typing import Any

import httpx
import numpy as np
import sounddevice as sd


class HoldToTalkRecorder:
    """Records 16kHz mono PCM audio while active and returns WAV bytes on stop."""

    def __init__(self, sample_rate: int = 16000) -> None:
        self.sample_rate = sample_rate
        self._chunks: list[np.ndarray[Any, Any]] = []
        self._stream: sd.InputStream | None = None
        self._lock = threading.Lock()

    def _callback(self, indata: np.ndarray[Any, Any], frames: int, time_info: Any, status: Any) -> None:
        del frames, time_info, status
        with self._lock:
            self._chunks.append(indata.copy())

    def start(self) -> None:
        with self._lock:
            self._chunks.clear()
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> bytes:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        with self._lock:
            if not self._chunks:
                pcm = np.zeros((0, 1), dtype="int16")
            else:
                pcm = np.concatenate(self._chunks, axis=0)
            self._chunks.clear()
        return pcm_to_wav_bytes(pcm, sample_rate=self.sample_rate)


def pcm_to_wav_bytes(pcm: np.ndarray[Any, Any], sample_rate: int = 16000) -> bytes:
    """Encode int16 mono numpy PCM samples as WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def record_fixed_seconds(seconds: float = 4.0, sample_rate: int = 16000) -> bytes:
    """Record fixed duration audio from default microphone as WAV bytes."""
    frames = max(1, int(round(seconds * sample_rate)))
    recording = sd.rec(frames, samplerate=sample_rate, channels=1, dtype="int16")
    sd.wait()
    return pcm_to_wav_bytes(recording, sample_rate=sample_rate)


def transcribe_via_server(wav_bytes: bytes, stt_url: str, timeout_s: float = 30.0) -> str:
    """Upload WAV audio to macbot_server Faster-Whisper endpoint and return text."""
    if not stt_url:
        raise RuntimeError("SKYFALL_STT_URL não configurado.")
    with httpx.Client(timeout=timeout_s) as client:
        resp = client.post(
            stt_url,
            files={"file": ("voice.wav", wav_bytes, "audio/wav")},
        )
        resp.raise_for_status()
        data = resp.json()
    return str(data.get("text", "")).strip()
