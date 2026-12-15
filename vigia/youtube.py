"""Todo lo que habla con YouTube: resolver el en vivo, leer el chat y contar espectadores."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .backoff import Backoff

log = logging.getLogger(__name__)

# Sesión de YouTube para yt-dlp (evita "Sign in to confirm you're not a bot").
# Se llena con use_browser_cookies() al arrancar, según YOUTUBE_COOKIES_FROM_BROWSER en .env.
_COOKIES_BROWSER: str = ""


def use_browser_cookies(spec: str) -> None:
    """spec como en yt-dlp: "chrome", "safari", "firefox", o "chrome:Profile 2" para otro perfil."""
    global _COOKIES_BROWSER
    _COOKIES_BROWSER = spec.strip()


def ytdlp_cookie_args() -> list[str]:
    return ["--cookies-from-browser", _COOKIES_BROWSER] if _COOKIES_BROWSER else []


def _ydl_cookie_opts() -> dict:
    if not _COOKIES_BROWSER:
        return {}
    browser, _, profile = _COOKIES_BROWSER.partition(":")
    return {"cookiesfrombrowser": (browser.lower(), profile or None, None, None)}


def is_bot_block(text: str) -> bool:
    return "confirm you" in text and "not a bot" in text


def fetch_live_info(url: str) -> dict:
    """Info del en vivo (id, url, espectadores). Acepta link del video o del canal (/live)."""
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "skip_download": True, **_ydl_cookie_opts()}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return {
        "id": info.get("id"),
        "url": f"https://www.youtube.com/watch?v={info['id']}" if info.get("id") else url,
        "title": info.get("title"),
        "is_live": info.get("is_live") or info.get("live_status") == "is_live",
        "viewers": info.get("concurrent_view_count"),
    }


class LiveUrlResolver:
    """Cachea la URL del video en vivo; se refresca si el canal reinicia la transmisión."""

    def __init__(self, url: str, refresh_seconds: int = 600):
        self.source_url = url
        self.refresh_seconds = refresh_seconds
        self._cached: str | None = None
        self.last_viewers: int | None = None
        self._cached_at = 0.0
        self._lock = threading.Lock()

    def __call__(self) -> str:
        with self._lock:
            if self._cached and time.time() - self._cached_at < self.refresh_seconds:
                return self._cached
            info = fetch_live_info(self.source_url)
            if not info["is_live"]:
                log.warning("Ojo: YouTube dice que %s no está en vivo ahora", self.source_url)
            self._cached = info["url"]
            self.last_viewers = info["viewers"]  # solo para mostrarlo en /estado
            self._cached_at = time.time()
            log.info("En vivo: %s (%s)", info["title"], self._cached)
            return self._cached

    def invalidate(self) -> None:
        with self._lock:
            self._cached = None


# Tipos de mensaje del chat de YouTube que leemos, y si son pagados (superchat, sticker, membresía).
CHAT_RENDERERS = {
    "liveChatTextMessageRenderer": False,
    "liveChatPaidMessageRenderer": True,
    "liveChatPaidStickerRenderer": True,
    "liveChatMembershipItemRenderer": True,
}


def _run_text(run: dict) -> str:
    if "text" in run:
        return run["text"]
    emoji = run.get("emoji") or {}
    if emoji.get("isCustomEmoji"):
        shortcuts = emoji.get("shortcuts") or []
        return f" {shortcuts[0]} " if shortcuts else " "
    return emoji.get("emojiId", "")  # emoji normal: el id ES el carácter (😱, 🔥…)


def parse_chat_line(raw: bytes | str) -> list[tuple[str, bool, float]]:
    """Una línea del archivo live_chat de yt-dlp → [(texto, es_pagado, timestamp)]."""
    try:
        obj = json.loads(raw)
    except ValueError:
        return []
    out = []
    for action in (obj.get("replayChatItemAction") or {}).get("actions") or []:
        item = (action.get("addChatItemAction") or {}).get("item") or {}
        for key, paid in CHAT_RENDERERS.items():
            r = item.get(key)
            if r:
                runs = (r.get("message") or {}).get("runs") or []
                text = "".join(_run_text(run) for run in runs)
                ts = int(r.get("timestampUsec") or 0) / 1e6
                out.append((text, paid, ts))
    return out


class ChatMonitor(threading.Thread):
    """Lee el chat en vivo con yt-dlp (que se mantiene al día con los cambios de YouTube).

    yt-dlp va escribiendo el chat en un archivo, una línea JSON por bloque de mensajes;
    aquí lo vamos leyendo conforme crece.
    """

    # Al conectar, YouTube manda mensajes de los últimos minutos; no deben contar como un pico.
    MAX_AGE_SECONDS = 60

    def __init__(self, url_resolver: LiveUrlResolver, detector, work_dir: Path = Path("data")):
        super().__init__(daemon=True, name="chat")
        self.url_resolver = url_resolver
        self.detector = detector
        self.chat_dir = work_dir / "chat"
        self.total_messages = 0
        self.last_message_at: float | None = None
        self._stop_event = threading.Event()
        self._proc: subprocess.Popen | None = None

    def stop(self) -> None:
        self._stop_event.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def run(self) -> None:
        backoff = Backoff()
        while not self._stop_event.is_set():
            started = time.time()
            reason = ""
            try:
                self._follow(self.url_resolver())
            except Exception as exc:  # noqa: BLE001
                reason = f" ({exc})"
                self.url_resolver.invalidate()
            if self._stop_event.is_set():
                break
            delay = backoff.next_delay(time.time() - started)
            log.warning("El chat se desconectó%s; reintentando en %.0f s", reason, delay)
            self._stop_event.wait(delay)

    def _follow(self, url: str) -> None:
        shutil.rmtree(self.chat_dir, ignore_errors=True)
        self.chat_dir.mkdir(parents=True, exist_ok=True)
        log.info("Leyendo chat de %s", url)
        with (self.chat_dir / "yt-dlp.log").open("wb") as errlog:
            self._proc = subprocess.Popen(
                ["yt-dlp", "--quiet", "--no-warnings", *ytdlp_cookie_args(), "--skip-download", "--write-subs",
                 "--sub-langs", "live_chat", "-o", str(self.chat_dir / "chat"), url],
                stdout=subprocess.DEVNULL, stderr=errlog,
            )
            try:
                path = self._wait_for_file()
                if path is not None:
                    self._tail(path)
            finally:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        self._proc.kill()
        if self._proc.returncode not in (0, None, -15):
            err = (self.chat_dir / "yt-dlp.log").read_text(errors="replace").strip()[-300:]
            if err:
                raise RuntimeError(err)

    def _wait_for_file(self) -> Path | None:
        deadline = time.time() + 60
        while time.time() < deadline and not self._stop_event.is_set() and self._proc.poll() is None:
            for name in ("chat.live_chat.json.part", "chat.live_chat.json"):
                if (self.chat_dir / name).exists():
                    return self.chat_dir / name
            self._stop_event.wait(0.5)
        return None

    def _tail(self, path: Path) -> None:
        buf = b""
        with path.open("rb") as fh:
            while not self._stop_event.is_set():
                chunk = fh.read()
                if not chunk:
                    if self._proc.poll() is not None:
                        break
                    self._stop_event.wait(0.5)
                    continue
                buf += chunk
                *lines, buf = buf.split(b"\n")
                for line in lines:
                    self._handle_line(line)

    def _handle_line(self, line: bytes) -> None:
        now = time.time()
        for text, paid, ts in parse_chat_line(line):
            if ts and ts < now - self.MAX_AGE_SECONDS:
                continue  # historial de antes de conectar
            self.detector.add_message(text, paid, now)
            self.total_messages += 1
            self.last_message_at = now


class ViewerPoller(threading.Thread):
    def __init__(self, url_resolver: LiveUrlResolver, detector, every_seconds: int = 90):
        super().__init__(daemon=True, name="viewers")
        self.url_resolver = url_resolver
        self.detector = detector
        self.every_seconds = every_seconds
        self.last_count: int | None = None
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        failures = 0
        while not self._stop_event.is_set():
            try:
                info = fetch_live_info(self.url_resolver())
                if info["viewers"]:
                    self.last_count = int(info["viewers"])
                    self.detector.add_viewers(self.last_count, time.time())
                failures = 0
            except Exception as exc:  # noqa: BLE001
                failures += 1
                log.debug("No se pudo leer espectadores: %s", exc)
            # Si falla seguido (p. ej. YouTube pide "no eres un bot"), espera más: hasta 30 min.
            self._stop_event.wait(min(self.every_seconds * 2 ** min(failures, 5), 1800))
