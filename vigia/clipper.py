"""Cortador: junta los pedazos del búfer, recorta, pasa a vertical 9:16 y quema subtítulos."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from .recorder import list_segments, segment_start, select_segments

log = logging.getLogger(__name__)

TELEGRAM_MAX_BYTES = 49 * 1024 * 1024

SUB_STYLE = (
    "FontName=Arial,FontSize=18,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
    "BorderStyle=1,Outline=2,Shadow=0,Alignment=2,MarginV=60"
)


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg falló: {' '.join(cmd[:6])}…\n{result.stderr[-1500:]}")


def vertical_filter(with_subs: bool, crop_bottom_pct: float = 0) -> str:
    """Fondo difuminado + video centrado, 1080x1920.

    crop_bottom_pct quita ese % de abajo de la imagen original (la banda de texto del programa).
    """
    crop = ""
    if crop_bottom_pct > 0:
        keep = 1 - min(crop_bottom_pct, 50) / 100
        crop = f"crop=iw:trunc(ih*{keep:.4f}/2)*2:0:0,"
    f = (
        f"[0:v]{crop}setpts=PTS-STARTPTS,split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bgb];"
        "[fg]scale=1080:-2[fgs];"
        "[bgb][fgs]overlay=(W-w)/2:(H-h)/2"
    )
    if with_subs:
        f += f",subtitles=subs.srt:force_style='{SUB_STYLE}'"
    return f + ",setsar=1[v]"  # píxeles cuadrados: que ningún reproductor lo vea estirado


def make_clip(
    buffer_dir: Path,
    out_dir: Path,
    name: str,
    start: float,
    end: float,
    segment_seconds: int,
    transcriber=None,
    crop_bottom_pct: float = 0,
) -> Path:
    segments = list_segments(buffer_dir)
    chosen = select_segments(segments, start, end, segment_seconds)
    if not chosen:
        raise RuntimeError("No hay video en el búfer para ese momento (¿la grabadora está corriendo?)")

    work = out_dir / f".tmp_{name}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        # 1) Copiar y juntar los pedazos (copiamos para que el limpiador no los borre a medio proceso).
        list_file = work / "list.txt"
        lines = []
        for i, seg in enumerate(chosen):
            local = work / f"{i:04}.ts"
            shutil.copy2(seg, local)
            lines.append(f"file '{local.name}'")
        list_file.write_text("\n".join(lines), encoding="utf-8")
        _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
              "-i", "list.txt", "-c", "copy", "raw.ts"], cwd=work)

        first_start = segment_start(chosen[0]) or start
        offset = max(0.0, start - first_start)
        duration = end - start

        # 2) Subtítulos sobre el audio ya recortado (así los tiempos cuadran).
        with_subs = False
        if transcriber is not None:
            try:
                _run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                      "-i", "raw.ts", "-ss", f"{offset:.2f}", "-t", f"{duration:.2f}", "-vn", "-ac", "1", "-ar", "16000",
                      "audio.wav"], cwd=work)
                with_subs = transcriber.transcribe_to_srt(work / "audio.wav", work / "subs.srt")
            except Exception as exc:  # noqa: BLE001 - sin subtítulos es mejor que sin clip
                log.warning("No se pudieron hacer subtítulos: %s", exc)

        # 3) Render vertical. Si pesa mucho para Telegram, se vuelve a comprimir.
        out_dir.mkdir(parents=True, exist_ok=True)
        final = out_dir / f"{name}.mp4"
        for crf in (24, 30, 35):
            _run([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                # -ss DESPUÉS de -i: ffmpeg lee desde el inicio y corta exacto. Antes de -i "salta"
                # directo y en estos .ts cae segundos tarde solo en el video → audio desfasado.
                "-i", "raw.ts", "-ss", f"{offset:.2f}", "-t", f"{duration:.2f}",
                "-filter_complex", vertical_filter(with_subs, crop_bottom_pct),
                "-map", "[v]", "-map", "0:a:0?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                str(final.resolve()),
            ], cwd=work)
            if final.stat().st_size <= TELEGRAM_MAX_BYTES:
                break
        return final
    finally:
        shutil.rmtree(work, ignore_errors=True)


def delete_old_clips(clips_dir: Path, max_age_seconds: float, now: float) -> int:
    """Borra los .mp4 terminados que ya tienen más de max_age_seconds. Devuelve cuántos borró."""
    if max_age_seconds <= 0 or not clips_dir.exists():
        return 0
    deleted = 0
    for path in clips_dir.glob("*.mp4"):
        try:
            if now - path.stat().st_mtime > max_age_seconds:
                path.unlink()
                deleted += 1
        except FileNotFoundError:
            pass
    return deleted
