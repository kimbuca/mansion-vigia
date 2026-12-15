import shutil
import subprocess
import time
from pathlib import Path

import pytest

from vigia.clipper import make_clip
from vigia.recorder import SEGMENT_PREFIX, SEGMENT_TIME_FORMAT, list_segments, select_segments
from vigia.subtitles import Word, words_to_srt


def seg_name(ts: float) -> str:
    return f"{SEGMENT_PREFIX}{time.strftime(SEGMENT_TIME_FORMAT, time.localtime(ts))}.ts"


def test_select_segments_traslape(tmp_path):
    base = 1_700_000_000
    for i in range(10):
        (tmp_path / seg_name(base + i * 6)).touch()
    segs = list_segments(tmp_path)
    chosen = select_segments(segs, base + 10, base + 25, 6)
    starts = [round(s - base) for s, p in segs if p in chosen]
    assert starts == [6, 12, 18, 24]


def test_srt_bloques_cortos():
    words = [Word(0.0, 0.3, " no"), Word(0.3, 0.6, " manches"), Word(0.6, 0.9, " qué"),
             Word(0.9, 1.2, " le"), Word(1.2, 1.5, " dijo"), Word(3.0, 3.4, " wey")]
    srt = words_to_srt(words, max_words=4)
    assert "1\n00:00:00,000 --> 00:00:01,200\nNO MANCHES QUÉ LE" in srt
    assert "2\n00:00:01,200 --> 00:00:01,500\nDIJO" in srt
    assert "3\n00:00:03,000 --> 00:00:03,400\nWEY" in srt


class FakeTranscriber:
    def transcribe_to_srt(self, audio_path: Path, srt_path: Path) -> bool:
        assert audio_path.exists()
        srt_path.write_text("1\n00:00:00,500 --> 00:00:02,000\nPRUEBA DE SUBTÍTULOS\n", encoding="utf-8")
        return True


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requiere ffmpeg")
def test_make_clip_vertical_con_subtitulos(tmp_path):
    buf = tmp_path / "buffer"
    buf.mkdir()
    base = int(time.time()) - 60
    # Genera 5 pedazos de 6 s de video horizontal 1280x720 con audio
    for i in range(5):
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc=size=1280x720:rate=30:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-f", "mpegts",
            str(buf / seg_name(base + i * 6)),
        ], check=True)

    out = make_clip(buf, tmp_path / "clips", "t", start=base + 4, end=base + 16,
                    segment_seconds=6, transcriber=FakeTranscriber())
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration",
         "-of", "default=nw=1", str(out)], capture_output=True, text=True, check=True).stdout
    assert "width=1080" in probe and "height=1920" in probe
    assert "codec_type=audio" in probe
    duration = float([l for l in probe.splitlines() if l.startswith("duration=")][0].split("=")[1])
    assert 11.0 <= duration <= 13.0
    assert not any((tmp_path / "clips").glob(".tmp_*"))  # limpia temporales
