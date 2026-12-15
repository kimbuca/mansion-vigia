"""Une todas las piezas: grabadora + chat + espectadores → detector → cortador → Telegram."""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime

import requests

from .clipper import delete_old_clips, make_clip
from .config import Config
from .detector import SpikeDetector, SpikeEvent
from .recorder import Recorder
from .subtitles import Transcriber
from .telegram import API, Telegram, redact, review_buttons
from .tiktok import TikTok
from .youtube import ChatMonitor, LiveUrlResolver, ViewerPoller

log = logging.getLogger(__name__)

# Solo nombres simples (sin "/" ni ".."), para que un botón nunca pueda tocar otro archivo.
CLIP_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
STATUS_SEP = "\n\n— "


@dataclass
class ClipJob:
    event: SpikeEvent
    pre: int
    post: int


def hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.tg = Telegram(cfg.telegram_token, cfg.telegram_chat_id)
        self.tiktok = TikTok(cfg.tiktok_client_key, cfg.tiktok_client_secret,
                             cfg.tiktok_redirect_uri, cfg.work_dir)
        self._busy_clips: set[str] = set()
        self._auto_clips: list[tuple[float, str, float]] = []  # (ts, motivo, fuerza) de la última hora
        self._busy_lock = threading.Lock()
        self.resolver = LiveUrlResolver(cfg.youtube_url)
        self.detector = SpikeDetector(
            bucket_seconds=cfg.bucket_seconds,
            baseline_minutes=cfg.baseline_minutes,
            sensitivity=cfg.sensitivity,
            paid_weight=cfg.paid_weight,
            keyword_weight=cfg.keyword_weight,
            keywords=cfg.keywords,
            cooldown_seconds=cfg.cooldown_seconds,
            viewer_jump_pct=cfg.viewer_jump_pct,
        )
        self.recorder = Recorder(self.resolver, cfg.buffer_dir, cfg.segment_seconds, cfg.max_height, cfg.buffer_minutes)
        self.chat = ChatMonitor(self.resolver, self.detector, cfg.work_dir)
        # Contar espectadores carga la página de YouTube una y otra vez (riesgo de bloqueo).
        # VIEWER_POLL_SECONDS=0 lo apaga; entonces solo detecta por el chat.
        self.viewers = (ViewerPoller(self.resolver, self.detector, cfg.viewer_poll_seconds)
                        if cfg.viewer_poll_seconds > 0 else None)
        self._threads = [t for t in (self.recorder, self.chat, self.viewers) if t is not None]
        self.transcriber = Transcriber(cfg.whisper_model, cfg.language) if cfg.subtitles else None
        self.jobs: queue.Queue[ClipJob] = queue.Queue()
        self.clips_made = 0
        self._stop_event = threading.Event()
        self._last_warn: dict[str, float] = {}
        self._started_at = time.time()

    # ---- ciclo principal ------------------------------------------------
    def run(self) -> None:
        self.cfg.clips_dir.mkdir(parents=True, exist_ok=True)
        for t in self._threads:
            t.start()
        threading.Thread(target=self._clip_worker, daemon=True, name="clipper").start()
        threading.Thread(target=self._command_loop, daemon=True, name="commands").start()
        self.tg.send_message(
            "✅ Vigía encendido.\n"
            f"Calentando ~{self.cfg.baseline_minutes // 2} min para aprender el ritmo normal del chat.\n"
            "Comandos: /clip, /clip 120, /estado, /top"
        )
        last_heartbeat = time.time()  # primer chequeo de salud a los 5 min
        try:
            while not self._stop_event.is_set():
                now = time.time()
                for event in self.detector.poll(now):
                    self._on_event(event)
                if now - last_heartbeat > 300:
                    last_heartbeat = now
                    self._heartbeat(now)
                self._stop_event.wait(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self) -> None:
        self._stop_event.set()
        for t in self._threads:
            t.stop()
        log.info("Vigía apagado")

    # ---- eventos --------------------------------------------------------
    def _allow_auto_clip(self, event: SpikeEvent) -> bool:
        """Límite de clips automáticos por hora. Ya en el límite, solo pasa un momento
        más fuerte que todos los de la última hora (comparando chat con chat, espectadores con espectadores)."""
        limit = self.cfg.max_clips_per_hour
        self._auto_clips = [(ts, r, x) for ts, r, x in self._auto_clips if event.ts - ts < 3600]
        if limit <= 0 or len(self._auto_clips) < limit:
            return True
        same = [x for _, r, x in self._auto_clips if r == event.reason]
        return not same or event.ratio > max(same)

    def _on_event(self, event: SpikeEvent, pre: int | None = None, post: int | None = None) -> None:
        log.info("PICO %s: %s", hhmm(event.ts), event.describe())
        if event.reason != "manual":
            if not self._allow_auto_clip(event):
                log.info("Saltado por el límite de %d clips/hora (no superó a los de esta hora)",
                         self.cfg.max_clips_per_hour)
                return
            self._auto_clips.append((event.ts, event.reason, event.ratio))
            self.tg.send_message(f"🚨 {hhmm(event.ts)} – {event.describe()}\nClip en camino (~1 min)…")
        self.jobs.put(ClipJob(event, pre or self.cfg.clip_pre_seconds, post or self.cfg.clip_post_seconds))

    def _clip_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                job = self.jobs.get(timeout=1)
            except queue.Empty:
                continue
            ready_at = job.event.ts + job.post + 2 * self.cfg.segment_seconds
            while time.time() < ready_at and not self._stop_event.is_set():
                time.sleep(1)
            name = datetime.fromtimestamp(job.event.ts).strftime("%Y%m%d_%H%M%S") + f"_{job.event.reason}"
            try:
                path = make_clip(
                    self.cfg.buffer_dir, self.cfg.clips_dir, name,
                    start=job.event.ts - job.pre, end=job.event.ts + job.post,
                    segment_seconds=self.cfg.segment_seconds, transcriber=self.transcriber,
                    crop_bottom_pct=self.cfg.crop_bottom_pct,
                )
                self.clips_made += 1
                caption = (
                    f"🎬 {hhmm(job.event.ts)} – {job.event.describe()}\n"
                    f"Duración: {job.pre + job.post}s.\n"
                    "✅ = a tus borradores de TikTok · ❌ = borrarlo"
                )
                if self.cfg.hashtags:
                    caption += f"\n\nPara copiar:\n{self.cfg.hashtags}"
                if not self.tg.send_video(path, caption, reply_markup=review_buttons(name)):
                    self.tg.send_message(f"Clip listo pero no se pudo enviar: {path}")
                log.info("Clip listo: %s", path)
            except Exception as exc:  # noqa: BLE001
                log.exception("Falló el clip")
                self.tg.send_message(f"⚠️ No se pudo hacer el clip de {hhmm(job.event.ts)}: {exc}"[:900])

    # ---- comandos desde Telegram ---------------------------------------
    def _command_loop(self) -> None:
        offset = None
        while not self._stop_event.is_set():
            try:
                params = {"timeout": 30, "allowed_updates": '["message","callback_query"]'}
                if offset is not None:
                    params["offset"] = offset
                r = requests.get(API.format(token=self.cfg.telegram_token, method="getUpdates"),
                                 params=params, timeout=40)
                for upd in r.json().get("result", []):
                    offset = upd["update_id"] + 1
                    if "callback_query" in upd:
                        self._handle_button(upd["callback_query"])
                        continue
                    msg = upd.get("message") or {}
                    if str((msg.get("chat") or {}).get("id")) != str(self.cfg.telegram_chat_id):
                        continue  # solo obedece a tu chat
                    if msg.get("date", 0) < self._started_at - 5:
                        continue  # ignora comandos viejos de antes de arrancar
                    self._handle_command((msg.get("text") or "").strip())
            except Exception as exc:  # noqa: BLE001
                log.debug("getUpdates: %s", redact(str(exc), self.cfg.telegram_token))
                self._stop_event.wait(5)

    def _handle_command(self, text: str) -> None:
        parts = text.split()
        if not parts:
            return
        cmd = parts[0].lower().split("@")[0]
        if cmd == "/clip":
            seconds = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 90
            seconds = max(15, min(seconds, self.cfg.buffer_minutes * 60 - 60))
            now = time.time()
            event = SpikeEvent(ts=now, reason="manual", score=0, baseline=0, ratio=1)
            self.tg.send_message(f"✂️ Haciendo clip de los últimos {seconds}s…")
            self._on_event(event, pre=seconds, post=1)
        elif cmd == "/top":
            minutes = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 5
            self.tg.send_message(self._top_text(time.time(), minutes))
        elif cmd == "/estado":
            self.tg.send_message(self._status_text(time.time()))

    # ---- botones ✅ / ❌ debajo de cada clip ------------------------------
    def _handle_button(self, cq: dict) -> None:
        msg = cq.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(self.cfg.telegram_chat_id):
            return  # solo obedece a tu chat
        action, _, name = (cq.get("data") or "").partition(":")
        message_id = msg.get("message_id")
        # Solo el texto original; los avisos de estado (✅/❌/⚠️/⏳) se agregan al final después de STATUS_SEP.
        caption = (msg.get("caption") or "").split(STATUS_SEP)[0]
        if action not in ("ok", "no") or not CLIP_NAME_RE.match(name):
            self.tg.answer_callback(cq.get("id", ""), "Botón desconocido")
            return
        path = self.cfg.clips_dir / f"{name}.mp4"

        with self._busy_lock:
            if name in self._busy_clips:
                self.tg.answer_callback(cq.get("id", ""), "Ya lo estoy procesando…")
                return
            self._busy_clips.add(name)
        handed_off = False
        try:
            if action == "no":
                path.unlink(missing_ok=True)
                self.tg.answer_callback(cq.get("id", ""), "Borrado 🗑️")
                # Se borra también de Telegram; si ya pasaron 48 h, Telegram no deja y solo se marca.
                if not self.tg.delete_message(message_id):
                    self.tg.edit_caption(message_id, f"{caption}{STATUS_SEP}❌ Descartado y borrado de la Mac.")
                log.info("Clip descartado: %s", name)
            elif not path.exists():
                self.tg.answer_callback(cq.get("id", ""), "Ya no está en la Mac")
                self.tg.edit_caption(message_id, f"{caption}{STATUS_SEP}⚠️ Este clip ya se borró de la Mac "
                                     f"(se guardan {self.cfg.clip_keep_days:g} días). Descárgalo de aquí y súbelo a mano.")
            elif not (self.tiktok.configured and self.tiktok.logged_in):
                # Los botones se quedan para que puedas tocar ✅ cuando TikTok ya esté conectado.
                self.tg.answer_callback(cq.get("id", ""), "TikTok no está conectado todavía")
                self.tg.send_message("⚠️ Para que ✅ suba a TikTok, conecta tu cuenta: python -m vigia tiktok-login "
                                     "(ver FLOW.md). El clip sigue guardado.")
            else:
                self.tg.answer_callback(cq.get("id", ""), "Subiendo a TikTok…")
                self.tg.edit_caption(message_id, f"{caption}{STATUS_SEP}⏳ Subiendo a tus borradores de TikTok…")
                threading.Thread(target=self._upload_to_tiktok, args=(name, path, message_id, caption),
                                 daemon=True, name=f"tiktok-{name}").start()
                handed_off = True  # el hilo de subida lo libera al terminar
        finally:
            if not handed_off:
                with self._busy_lock:
                    self._busy_clips.discard(name)

    def _upload_to_tiktok(self, name: str, path, message_id: int, caption: str) -> None:
        try:
            publish_id = self.tiktok.upload_draft(path)
            self.tiktok.wait_until_in_inbox(publish_id)
            self.tg.edit_caption(message_id, f"{caption}{STATUS_SEP}✅ En tus borradores de TikTok. Abre TikTok → "
                                 "notificaciones (bandeja) para ponerle gancho, hashtags y publicarlo.")
            log.info("Clip %s en borradores de TikTok (%s)", name, publish_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("Falló la subida a TikTok")
            self.tg.edit_caption(message_id, f"{caption}{STATUS_SEP}⚠️ No se pudo subir a TikTok: {exc}"[:1000],
                                 reply_markup=review_buttons(name))  # vuelven los botones para reintentar
        finally:
            with self._busy_lock:
                self._busy_clips.discard(name)

    # ---- salud ----------------------------------------------------------
    def _status_text(self, now: float) -> str:
        s = self.detector.stats(now)
        age = self.recorder.newest_segment_age()
        chat_age = now - self.chat.last_message_at if self.chat.last_message_at else None
        count = s["viewers"] or self.resolver.last_viewers
        viewers = f"{count:,}" if count else "?"
        return (
            "📊 Estado del vigía\n"
            f"Grabando: {'sí' if age is not None and age < 60 else 'NO'}"
            f"{f' (último pedazo hace {age:.0f}s)' if age is not None else ''}\n"
            f"Chat: {self.chat.total_messages:,} mensajes"
            f"{f' (último hace {chat_age:.0f}s)' if chat_age is not None else ''}\n"
            f"Actividad: {s['last_bucket_score']:.0f} (normal ~{s['baseline']:.0f})\n"
            f"Espectadores: {viewers}\n"
            f"Clips hechos: {self.clips_made}\n\n"
            + self._top_text(now, 5, 5)
        )

    def _top_text(self, now: float, minutes: int = 5, n: int = 8) -> str:
        minutes = max(1, min(minutes, self.detector.memory_minutes))
        top, total = self.detector.top_terms(now, minutes, n)
        if not top:
            return f"🔥 Últimos {minutes} min: nadie mencionó tus palabras clave ({total:,} mensajes)."
        lines = [f"🔥 De qué habla el chat (últimos {minutes} min, {total:,} mensajes):"]
        for term, count in top:
            pct = f" ({count * 100 / total:.0f}%)" if total else ""
            lines.append(f"  {term}: {count:,}{pct}")
        return "\n".join(lines)

    def _warn_once(self, key: str, text: str, every: int = 900) -> None:
        now = time.time()
        if now - self._last_warn.get(key, 0) > every:
            self._last_warn[key] = now
            self.tg.send_message(text)

    def _heartbeat(self, now: float) -> None:
        log.info(self._status_text(now).replace("\n", " | "))
        deleted = delete_old_clips(self.cfg.clips_dir, self.cfg.clip_keep_days * 86400, now)
        if deleted:
            log.info("Borré %d clip(s) de más de %g días", deleted, self.cfg.clip_keep_days)
        age = self.recorder.newest_segment_age()
        if age is None or age > 120:
            self._warn_once("rec", "⚠️ La grabadora no está guardando video. ¿Se cayó la transmisión o el internet?")
        if self.chat.last_message_at is None or now - self.chat.last_message_at > 300:
            self._warn_once("chat", "⚠️ No llegan mensajes del chat desde hace rato. Reviso y reintento solo.")
