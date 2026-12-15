"""Subtítulos estilo TikTok con Whisper (corre local, no gasta créditos)."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class Word:
    start: float
    end: float
    text: str


def _fmt(t: float) -> str:
    t = max(t, 0.0)
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def words_to_srt(words: list[Word], max_words: int = 4, max_gap: float = 0.8, uppercase: bool = True) -> str:
    """Agrupa palabras en bloques cortos (2-4 palabras), como los subtítulos de TikTok."""
    chunks: list[list[Word]] = []
    for w in words:
        text = w.text.strip()
        if not text:
            continue
        w = Word(w.start, w.end, text)
        if chunks and len(chunks[-1]) < max_words and w.start - chunks[-1][-1].end <= max_gap:
            chunks[-1].append(w)
        else:
            chunks.append([w])

    lines = []
    for i, chunk in enumerate(chunks, 1):
        text = " ".join(w.text for w in chunk)
        if uppercase:
            text = text.upper()
        lines.append(f"{i}\n{_fmt(chunk[0].start)} --> {_fmt(chunk[-1].end)}\n{text}\n")
    return "\n".join(lines)


def _read_wav(path: Path):
    """Lee el WAV (16 kHz mono, 16 bits) que hace el cortador como arreglo float32.

    Se lo pasamos a Whisper ya decodificado para no depender de PyAV, cuyas
    versiones nuevas rompen el lector de audio de faster-whisper.
    """
    import wave

    import numpy as np

    with wave.open(str(path), "rb") as wf:
        if wf.getsampwidth() != 2 or wf.getnchannels() != 1 or wf.getframerate() != 16000:
            raise ValueError("audio.wav debe ser 16 kHz mono de 16 bits")
        frames = wf.readframes(wf.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


class Transcriber:
    def __init__(self, model_name: str = "small", language: str = "es"):
        self.model_name = model_name
        self.language = language
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            log.info("Cargando Whisper (%s)… la primera vez descarga el modelo", self.model_name)
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        return self._model

    def transcribe_to_srt(self, audio_path: Path, srt_path: Path) -> bool:
        with self._lock:
            model = self._load()
            segments, _ = model.transcribe(
                _read_wav(audio_path), language=self.language, vad_filter=True, word_timestamps=True
            )
            words = [Word(w.start, w.end, w.word) for seg in segments for w in (seg.words or [])]
        if not words:
            return False
        srt_path.write_text(words_to_srt(words), encoding="utf-8")
        return True
