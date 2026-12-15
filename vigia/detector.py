"""Detector de picos: compara la actividad reciente del chat contra su línea base.

Es lógica pura (sin red ni archivos) para poder probarla con pytest.
"""

from __future__ import annotations

import statistics
import threading
from collections import Counter, deque
from dataclasses import dataclass, field


# Caracteres invisibles que se cuelan al copiar texto (y el "estilo emoji" U+FE0F),
# que harían que "itati" o "❤️‍🔥" nunca coincidan.
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u2060\ufeff\ufe0f"))


def normalize_text(text: str) -> str:
    return text.translate(_INVISIBLE).lower()


@dataclass
class Bucket:
    messages: int = 0
    paid: int = 0
    keyword_hits: int = 0
    terms: Counter = field(default_factory=Counter)

    def score(self, paid_weight: float, keyword_weight: float) -> float:
        return self.messages + paid_weight * self.paid + keyword_weight * self.keyword_hits


@dataclass
class SpikeEvent:
    ts: float  # momento (epoch) en que empezó el pico
    reason: str  # "chat", "viewers" o "manual"
    score: float
    baseline: float
    ratio: float
    top_terms: list[str] = field(default_factory=list)

    def describe(self) -> str:
        if self.reason == "manual":
            return "Clip pedido por ti"
        if self.reason == "viewers":
            return f"Salto de espectadores: {int(self.baseline):,} → {int(self.score):,} (+{(self.ratio - 1) * 100:.0f}%)"
        terms = f" | palabras: {', '.join(self.top_terms)}" if self.top_terms else ""
        return f"Chat x{self.ratio:.1f} sobre lo normal{terms}"


class SpikeDetector:
    def __init__(
        self,
        bucket_seconds: int = 10,
        baseline_minutes: int = 10,
        sensitivity: float = 2.5,
        paid_weight: float = 8.0,
        keyword_weight: float = 3.0,
        keywords: list[str] | None = None,
        cooldown_seconds: int = 180,
        viewer_jump_pct: float = 12.0,
        min_baseline: float = 5.0,
    ) -> None:
        self.bucket_seconds = bucket_seconds
        self.baseline_n = max(3, int(baseline_minutes * 60 / bucket_seconds))
        self.sensitivity = sensitivity
        self.paid_weight = paid_weight
        self.keyword_weight = keyword_weight
        self.keywords = [k for k in (normalize_text(k).strip() for k in (keywords or [])) if k]
        self.cooldown_seconds = cooldown_seconds
        self.viewer_jump_pct = viewer_jump_pct
        self.min_baseline = min_baseline

        self._buckets: dict[int, Bucket] = {}
        self._first_bucket: int | None = None
        self._last_evaluated: int | None = None
        self._last_event_ts: float = float("-inf")
        self._viewers: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    # ---- entradas -------------------------------------------------------
    def add_message(self, text: str, is_paid: bool, ts: float) -> None:
        idx = int(ts // self.bucket_seconds)
        lowered = normalize_text(text or "")
        with self._lock:
            if self._first_bucket is None:
                self._first_bucket = idx
            b = self._buckets.setdefault(idx, Bucket())
            b.messages += 1
            if is_paid:
                b.paid += 1
            for kw in self.keywords:
                if kw in lowered:
                    b.keyword_hits += 1
                    b.terms[kw] += 1

    def add_viewers(self, count: int, ts: float) -> None:
        with self._lock:
            self._viewers.append((ts, count))
            while self._viewers and ts - self._viewers[0][0] > 15 * 60:
                self._viewers.popleft()

    # ---- evaluación -----------------------------------------------------
    def poll(self, now: float) -> list[SpikeEvent]:
        """Llamar seguido (p. ej. cada segundo). Devuelve los picos nuevos."""
        events: list[SpikeEvent] = []
        with self._lock:
            chat_event = self._check_chat(now)
            if chat_event:
                events.append(chat_event)
            viewer_event = self._check_viewers(now)
            if viewer_event:
                events.append(viewer_event)
            self._prune(now)
        return events

    def _score(self, idx: int) -> float:
        b = self._buckets.get(idx)
        return b.score(self.paid_weight, self.keyword_weight) if b else 0.0

    def _check_chat(self, now: float) -> SpikeEvent | None:
        if self._first_bucket is None:
            return None
        current = int(now // self.bucket_seconds) - 1  # último bucket ya cerrado
        if self._last_evaluated is not None and current <= self._last_evaluated:
            return None
        self._last_evaluated = current

        # Calentamiento: necesitamos suficiente historia para la línea base.
        if current - self._first_bucket < self.baseline_n // 2:
            return None

        start = max(self._first_bucket, current - self.baseline_n)
        history = [self._score(i) for i in range(start, current)]
        if not history:
            return None
        baseline = max(statistics.median(history), self.min_baseline)
        score = self._score(current)
        ratio = score / baseline
        ts = current * self.bucket_seconds

        if ratio < self.sensitivity or not self._cooldown_ok(ts):
            return None

        self._last_event_ts = ts
        bucket = self._buckets.get(current, Bucket())
        top = [term for term, _ in bucket.terms.most_common(3)]
        return SpikeEvent(ts=ts, reason="chat", score=score, baseline=baseline, ratio=ratio, top_terms=top)

    def _check_viewers(self, now: float) -> SpikeEvent | None:
        if len(self._viewers) < 2:
            return None
        latest_ts, latest = self._viewers[-1]
        window = [c for t, c in self._viewers if 2 * 60 <= latest_ts - t <= 6 * 60]
        if not window:
            return None
        ref = min(window)
        if ref <= 0:
            return None
        jump_pct = (latest - ref) / ref * 100
        if jump_pct < self.viewer_jump_pct or not self._cooldown_ok(latest_ts):
            return None
        self._last_event_ts = latest_ts
        return SpikeEvent(ts=latest_ts, reason="viewers", score=latest, baseline=ref, ratio=latest / ref)

    def _cooldown_ok(self, ts: float) -> bool:
        return ts - self._last_event_ts >= self.cooldown_seconds

    def _prune(self, now: float) -> None:
        keep_from = int(now // self.bucket_seconds) - self.baseline_n - 5
        for idx in [i for i in self._buckets if i < keep_from]:
            del self._buckets[idx]
        if self._first_bucket is not None and self._first_bucket < keep_from:
            # Mantener el "inicio" para que el calentamiento no se repita.
            self._first_bucket = min(self._first_bucket, keep_from)

    # ---- utilidades -----------------------------------------------------
    @property
    def memory_minutes(self) -> int:
        """Cuántos minutos de chat recuerda el detector (para /top)."""
        return int(self.baseline_n * self.bucket_seconds // 60)

    def top_terms(self, now: float, minutes: float = 10, n: int = 8) -> tuple[list[tuple[str, int]], int]:
        """Palabras clave más mencionadas en los últimos `minutes` y total de mensajes en ese rato."""
        with self._lock:
            since = int((now - minutes * 60) // self.bucket_seconds)
            total, counts = 0, Counter()
            for idx, b in self._buckets.items():
                if idx >= since:
                    total += b.messages
                    counts.update(b.terms)
            return counts.most_common(n), total

    def stats(self, now: float) -> dict:
        with self._lock:
            current = int(now // self.bucket_seconds) - 1
            history = [self._score(i) for i in range(current - self.baseline_n, current)]
            return {
                "last_bucket_score": self._score(current),
                "baseline": statistics.median(history) if history else 0,
                "viewers": self._viewers[-1][1] if self._viewers else None,
            }
