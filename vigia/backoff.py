"""Espera creciente entre reintentos, para no insistirle a YouTube cuando nos está bloqueando."""

from __future__ import annotations


class Backoff:
    """10 s, 20 s, 40 s… hasta `maximum` mientras las conexiones fallen rápido.

    Si la última conexión aguantó más de `healthy_after` segundos, se vuelve a empezar desde `base`.
    """

    def __init__(self, base: float = 10, maximum: float = 300, healthy_after: float = 120):
        self.base = base
        self.maximum = maximum
        self.healthy_after = healthy_after
        self._delay = 0.0

    def next_delay(self, ran_for: float) -> float:
        if ran_for >= self.healthy_after or self._delay == 0:
            self._delay = self.base
        else:
            self._delay = min(self._delay * 2, self.maximum)
        return self._delay
