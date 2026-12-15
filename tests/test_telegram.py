import json

import requests

from vigia.telegram import Telegram, review_buttons


class Resp:
    def raise_for_status(self):
        pass


def test_clase_real_manda_todo_y_no_filtra_el_token(tmp_path, monkeypatch, caplog):
    calls = []

    def fake_post(url, data=None, files=None, timeout=None):
        calls.append((url.rsplit("/", 1)[1], data))
        if url.endswith("/sendMessage") and data["text"] == "falla":
            raise requests.HTTPError(f"502 for url: {url}")
        return Resp()

    monkeypatch.setattr("vigia.telegram.requests.post", fake_post)
    tg = Telegram("SECRETO123", "42")
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")

    tg.send_message("hola")
    assert tg.send_video(video, "clip", reply_markup=review_buttons("a"))
    tg.answer_callback("cb", "ok")
    tg.edit_caption(7, "nuevo")
    tg.send_message("falla")

    methods = [m for m, _ in calls]
    assert methods == ["sendMessage", "sendVideo", "answerCallbackQuery", "editMessageCaption", "sendMessage"]
    sent_video = calls[1][1]
    assert sent_video["width"] == "1080" and sent_video["height"] == "1920"
    assert json.loads(sent_video["reply_markup"])["inline_keyboard"][0][0]["callback_data"] == "ok:a"
    assert "SECRETO123" not in caplog.text and "<TOKEN>" in caplog.text
