import shutil
import subprocess
import threading
import time

import pytest

from vigia.app import App
from vigia.config import Config
from tests.test_clipper import seg_name


class FakeTelegram:
    def __init__(self):
        self.messages, self.videos = [], []

    def send_message(self, text):
        self.messages.append(text)

    def send_video(self, path, caption, reply_markup=None):
        self.videos.append((path, caption))
        self.markups = getattr(self, "markups", []) + [reply_markup]
        return True


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requiere ffmpeg")
def test_comando_clip_genera_y_envia(tmp_path):
    cfg = Config(youtube_url="x", telegram_token="t", telegram_chat_id="1",
                 work_dir=tmp_path, segment_seconds=6, subtitles=False)
    app = App(cfg)
    app.tg = FakeTelegram()
    cfg.buffer_dir.mkdir(parents=True)
    now = int(time.time())
    for i in range(6):  # últimos 36 s de "transmisión"
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=6",
            "-f", "lavfi", "-i", "sine=duration=6",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-f", "mpegts",
            str(cfg.buffer_dir / seg_name(now - 50 + i * 6)),
        ], check=True)

    worker = threading.Thread(target=app._clip_worker, daemon=True)
    worker.start()
    # El usuario manda "/clip 20" desde Telegram; se simula que el pedido llegó hace 15 s
    real_time = time.time
    try:
        time.time = lambda: real_time() - 15
        app._handle_command("/clip 20")
    finally:
        time.time = real_time

    deadline = time.time() + 60
    while not app.tg.videos and time.time() < deadline:
        time.sleep(0.5)
    app._stop_event.set()

    assert app.tg.videos, app.tg.messages
    path, caption = app.tg.videos[0]
    assert path.exists() and "Clip pedido por ti" in caption
    assert app.clips_made == 1
    buttons = app.tg.markups[0]["inline_keyboard"][0]
    assert [b["callback_data"].split(":")[0] for b in buttons] == ["ok", "no"]
