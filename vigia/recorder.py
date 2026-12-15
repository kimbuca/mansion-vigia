"""Grabadora: guarda la transmisión en pedazos cortos y borra los viejos (búfer circular)."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from pathlib import Path

from .backoff import Backoff
from .youtube import ytdlp_cookie_args

log = logging.getLogger(__name__)

SEGMENT_PREFIX = "seg_"
SEGMENT_TIME_FORMAT = "%Y%m%d-%H%M%S"


def segment_start(path: Path) -> float | None:
    """Convierte 'seg_20261118-031205.ts' en un timestamp epoch (hora local)."""
    stem = path.stem
    if not stem.startswith(SEGMENT_PREFIX):
        return None
    try:
        return time.mktime(time.strptime(stem[len(SEGMENT_PREFIX):], SEGMENT_TIME_FORMAT))
    except ValueError:
        return None


def list_segments(buffer_dir: Path) -> list[tuple[float, Path]]:
    segs = []
    for p in buffer_dir.glob(f"{SEGMENT_PREFIX}*.ts"):
        ts = segment_start(p)
        if ts is not None:
            segs.append((ts, p))
    segs.sort()
    return segs


def select_segments(
    segments: list[tuple[float, Path]], start: float, end: float, segment_seconds: float
) -> list[Path]:
    """Pedazos que se traslapan con [start, end]. El fin de cada pedazo es el inicio del siguiente."""
    chosen = []
    for i, (seg_start, path) in enumerate(segments):
        seg_end = segments[i + 1][0] if i + 1 < len(segments) else seg_start + segment_seconds
        if seg_start < end and seg_end > start:
            chosen.append(path)
    return chosen


class Recorder(threading.Thread):
    def __init__(self, url_resolver, buffer_dir: Path, segment_seconds: int, max_height: int, buffer_minutes: int):
        super().__init__(daemon=True, name="recorder")
        self.url_resolver = url_resolver  # función que devuelve la URL del en vivo actual
        self.buffer_dir = buffer_dir
        self.segment_seconds = segment_seconds
        self.max_height = max_height
        self.buffer_minutes = buffer_minutes
        self._stop_event = threading.Event()
        self._procs: list[subprocess.Popen] = []

    def stop(self) -> None:
        self._stop_event.set()
        for p in self._procs:
            if p.poll() is None:
                p.terminate()

    def newest_segment_age(self) -> float | None:
        segs = list_segments(self.buffer_dir)
        if not segs:
            return None
        newest = max(p.stat().st_mtime for _, p in segs[-3:])
        return time.time() - newest

    def run(self) -> None:
        self.buffer_dir.mkdir(parents=True, exist_ok=True)
        cleaner = threading.Thread(target=self._clean_loop, daemon=True, name="buffer-cleaner")
        cleaner.start()
        backoff = Backoff()
        while not self._stop_event.is_set():
            started = time.time()
            try:
                url = self.url_resolver()
                self._record(url)
            except Exception as exc:  # noqa: BLE001 - queremos que nunca muera
                log.exception("Error en la grabadora: %s", exc)
            if not self._stop_event.is_set():
                delay = backoff.next_delay(time.time() - started)
                log.warning("La grabación se cortó; reintentando en %.0f s", delay)
                self._stop_event.wait(delay)

    def _record(self, url: str) -> None:
        ytdlp_cmd = [
            "yt-dlp", "--quiet", "--no-warnings", *ytdlp_cookie_args(), "--no-part",
            # YouTube suele servir video y audio separados: pedimos ambos y yt-dlp los une.
            "-f", f"bv*[height<={self.max_height}]+ba/b[height<={self.max_height}]/b",
            "--hls-use-mpegts",
            # Video y audio llegan por conexiones separadas. Sin -copyts, ffmpeg pone cada una en
            # cero por su lado y el audio queda desfasado; con -copyts conserva el reloj de YouTube,
            # que es el mismo para ambas, y quedan sincronizados.
            "--downloader-args", "ffmpeg_o:-copyts",
            "-o", "-", url,
        ]
        ffmpeg_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-i", "pipe:0",
            "-map", "0:v:0?", "-map", "0:a:0?",
            "-c", "copy",
            "-f", "segment",
            "-segment_time", str(self.segment_seconds),
            "-reset_timestamps", "1",
            "-strftime", "1",
            str(self.buffer_dir / f"{SEGMENT_PREFIX}{SEGMENT_TIME_FORMAT}.ts"),
        ]
        log.info("Grabando %s", url)
        ytdlp = subprocess.Popen(ytdlp_cmd, stdout=subprocess.PIPE)
        ffmpeg = subprocess.Popen(ffmpeg_cmd, stdin=ytdlp.stdout)
        ytdlp.stdout.close()  # para que ffmpeg reciba EOF si yt-dlp muere
        self._procs = [ytdlp, ffmpeg]
        while not self._stop_event.is_set():
            if ffmpeg.poll() is not None or ytdlp.poll() is not None:
                break
            self._stop_event.wait(2)
        for p in self._procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()

    def _clean_loop(self) -> None:
        while not self._stop_event.is_set():
            cutoff = time.time() - self.buffer_minutes * 60
            for ts, path in list_segments(self.buffer_dir):
                if ts < cutoff:
                    path.unlink(missing_ok=True)
            self._stop_event.wait(30)
