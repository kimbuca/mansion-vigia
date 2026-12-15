import os
import threading
import time

from vigia.app import STATUS_SEP, App
from vigia.clipper import delete_old_clips
from vigia.config import Config
from vigia.tiktok import TikTok


class FakeTelegram:
    def __init__(self):
        self.messages, self.answers, self.edits = [], [], []

    def send_message(self, text):
        self.messages.append(text)

    def answer_callback(self, cid, text=""):
        self.answers.append(text)

    def edit_caption(self, message_id, caption, reply_markup=None):
        self.edits.append((message_id, caption, reply_markup))

    can_delete = False
    deleted = ()

    def delete_message(self, message_id):
        self.deleted = (*self.deleted, message_id)
        return self.can_delete


class FakeTikTok:
    configured = True
    logged_in = True

    def __init__(self):
        self.uploaded = []
        self.done = threading.Event()

    def upload_draft(self, path):
        self.uploaded.append(path)
        return "pub_1"

    def wait_until_in_inbox(self, publish_id):
        self.done.set()


def make_app(tmp_path):
    cfg = Config(youtube_url="x", telegram_token="t", telegram_chat_id="1", work_dir=tmp_path, subtitles=False)
    app = App(cfg)
    app.tg = FakeTelegram()
    cfg.clips_dir.mkdir(parents=True)
    return app


def press(app, data, chat_id="1", caption="🎬 15:00 – Chat x3.0"):
    app._handle_button({"id": "cb", "data": data,
                        "message": {"message_id": 7, "chat": {"id": chat_id}, "caption": caption}})


def test_cruz_borra_el_clip(tmp_path):
    app = make_app(tmp_path)
    clip = app.cfg.clips_dir / "20261118_150000_chat.mp4"
    clip.write_bytes(b"x")
    press(app, "no:20261118_150000_chat")
    assert not clip.exists()
    assert "Descartado" in app.tg.edits[-1][1]


def test_paloma_sube_a_tiktok(tmp_path):
    app = make_app(tmp_path)
    app.tiktok = FakeTikTok()
    clip = app.cfg.clips_dir / "20261118_150000_chat.mp4"
    clip.write_bytes(b"x")
    press(app, "ok:20261118_150000_chat")
    assert app.tiktok.done.wait(5)
    deadline = time.time() + 5
    while "borradores de TikTok." not in app.tg.edits[-1][1] and time.time() < deadline:
        time.sleep(0.05)
    assert app.tiktok.uploaded == [clip]
    assert "borradores de TikTok." in app.tg.edits[-1][1]
    assert clip.exists()  # se queda en la Mac hasta la limpieza de 2 días


def test_paloma_sin_tiktok_conectado_avisa(tmp_path):
    app = make_app(tmp_path)
    (app.cfg.clips_dir / "a.mp4").write_bytes(b"x")
    press(app, "ok:a")
    assert any("tiktok-login" in m for m in app.tg.messages)
    assert not app.tg.edits  # los botones se quedan para volver a intentar


def test_boton_de_otro_chat_o_nombre_raro_no_hace_nada(tmp_path):
    app = make_app(tmp_path)
    secret = tmp_path / "secreto.mp4"
    secret.write_bytes(b"x")
    press(app, "no:../secreto")
    press(app, "no:a", chat_id="999")
    assert secret.exists()
    assert app.tg.answers == ["Botón desconocido"]


def test_reintento_no_acumula_avisos(tmp_path):
    app = make_app(tmp_path)
    (app.cfg.clips_dir / "a.mp4").write_bytes(b"x")
    base = "🎬 clip\nDuración: 90s\n\nPara copiar:\n#LaMansionVIP2 #LaMansionVIP"
    press(app, "no:a", caption=base + STATUS_SEP + "⚠️ No se pudo subir a TikTok: x")
    assert app.tg.edits[-1][1] == base + STATUS_SEP + "❌ Descartado y borrado de la Mac."


def test_borra_clips_de_mas_de_2_dias(tmp_path):
    old, new = tmp_path / "old.mp4", tmp_path / "new.mp4"
    for f in (old, new):
        f.write_bytes(b"x")
    now = time.time()
    os.utime(old, (now - 3 * 86400, now - 3 * 86400))
    assert delete_old_clips(tmp_path, 2 * 86400, now) == 1
    assert not old.exists() and new.exists()


def test_tiktok_sube_en_un_pedazo(tmp_path, monkeypatch):
    import json

    tk = TikTok("key", "secret", "https://example.com/cb", tmp_path)
    tk.token_file.write_text(json.dumps({"access_token": "AT", "expires_at": time.time() + 3600}))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0123456789")
    calls = {}

    class Resp:
        def __init__(self, body, code=200):
            self.status_code, self._body, self.text = code, body, json.dumps(body)
            self.content = b"1"

        def json(self):
            return self._body

    def fake_post(url, json=None, **kw):
        calls["init"] = (url, json, kw["headers"]["Authorization"])
        return Resp({"data": {"publish_id": "p1", "upload_url": "https://up"}, "error": {"code": "ok"}})

    def fake_put(url, data=None, headers=None, **kw):
        calls["put"] = (url, headers)
        return Resp({}, 201)

    monkeypatch.setattr("vigia.tiktok.requests.post", fake_post)
    monkeypatch.setattr("vigia.tiktok.requests.put", fake_put)
    assert tk.upload_draft(video) == "p1"
    url, body, auth = calls["init"]
    assert url.endswith("/v2/post/publish/inbox/video/init/") and auth == "Bearer AT"
    assert body["source_info"] == {"source": "FILE_UPLOAD", "video_size": 10, "chunk_size": 10, "total_chunk_count": 1}
    assert calls["put"][1]["Content-Range"] == "bytes 0-9/10"


def test_login_link_y_url_de_regreso(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    tk = TikTok("key", "secret", "http://localhost:8765/callback", tmp_path)
    q = parse_qs(urlparse(tk.start_login()).query)
    assert q["scope"] == ["user.info.basic,video.upload"] and "code_challenge" in q
    sent = {}

    class Resp:
        status_code, content = 200, b"1"

        def json(self):
            return {"access_token": "AT", "refresh_token": "RT", "expires_in": 86400, "refresh_expires_in": 3e7}

    monkeypatch.setattr("vigia.tiktok.requests.post", lambda url, data=None, **kw: sent.update(data) or Resp())
    tk.finish_login(f"http://localhost:8765/callback?code=ABC&state={q['state'][0]}")
    assert sent["code"] == "ABC" and sent["code_verifier"]
    assert tk.access_token() == "AT"


def test_keywords_ignoran_invisibles_y_se_suman(monkeypatch, tmp_path):
    from vigia.config import load_config
    from vigia.detector import SpikeDetector

    monkeypatch.setenv("KEYWORDS", "\u200b\u200bitati,❤\u200d🔥")
    cfg = load_config(tmp_path / "no-existe.env")
    assert "pelea" in cfg.keywords  # las de siempre siguen
    det = SpikeDetector(keywords=cfg.keywords)
    det.add_message("ITATI ❤️\u200d🔥", ts=1000.0, is_paid=False)
    terms = {t for b in det._buckets.values() for t in b.terms}
    assert {"itati", "❤\u200d🔥"} <= terms  # (🔥 de la lista de siempre también cuenta)


def test_limite_por_hora_deja_pasar_solo_momentos_mas_fuertes(tmp_path):
    from vigia.detector import SpikeEvent

    app = make_app(tmp_path)
    app.cfg.max_clips_per_hour = 2

    def ev(minute, ratio, reason="chat"):
        return SpikeEvent(ts=1000 + minute * 60, reason=reason, score=0, baseline=0, ratio=ratio)

    for e in (ev(0, 3.0), ev(5, 4.0)):
        app._on_event(e)
    app._on_event(ev(10, 3.5))            # ya hay 2 y no supera al de 4.0 → saltado
    app._on_event(ev(15, 6.0))            # más fuerte que todos → entra
    app._on_event(ev(20, 1.2, "viewers"))  # primer pico de espectadores de la hora → entra
    app._on_event(ev(80, 2.6))            # ya pasó una hora de todos los anteriores → entra
    assert app.jobs.qsize() == 5
    app._handle_command("/clip")          # /clip nunca se limita
    assert app.jobs.qsize() == 6


def test_top_cuenta_palabras_del_chat(tmp_path):
    app = make_app(tmp_path)
    app.detector.keywords = ["itati", "joao"]
    now = time.time()
    for text in ("ITATI reina", "itati", "joao jaja", "hola"):
        app.detector.add_message(text, False, now - 30)
    txt = app._top_text(now, 5)
    assert "itati: 2 (50%)" in txt and "joao: 1 (25%)" in txt and "4 mensajes" in txt
    app._handle_command("/top")
    assert app.tg.messages[-1].startswith("🔥")


def test_cruz_borra_el_mensaje_de_telegram(tmp_path):
    app = make_app(tmp_path)
    app.tg.can_delete = True
    clip = app.cfg.clips_dir / "a.mp4"
    clip.write_bytes(b"x")
    press(app, "no:a")
    assert not clip.exists() and app.tg.deleted == (7,) and not app.tg.edits
