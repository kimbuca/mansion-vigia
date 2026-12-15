"""Avisos por Telegram (API HTTP directa con requests)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import requests

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"


class Telegram:
    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id

    def _url(self, method: str) -> str:
        return API.format(token=self.token, method=method)

    def _safe(self, exc: Exception) -> str:
        """El error trae la URL con el token del bot; nunca debe quedar en el log."""
        return redact(str(exc), self.token)


    def send_message(self, text: str) -> None:
        try:
            r = requests.post(self._url("sendMessage"), data={"chat_id": self.chat_id, "text": text}, timeout=20)
            r.raise_for_status()
        except requests.RequestException as exc:
            log.error("Telegram sendMessage falló: %s", self._safe(exc))

    def send_video(self, path: Path, caption: str, reply_markup: dict | None = None) -> bool:
        # Sin width/height Telegram adivina la forma del video y a veces lo muestra estirado.
        data = {"chat_id": self.chat_id, "caption": caption[:1000], "supports_streaming": "true",
                "width": "1080", "height": "1920"}
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)
        try:
            with path.open("rb") as fh:
                r = requests.post(
                    self._url("sendVideo"), data=data,
                    files={"video": (path.name, fh, "video/mp4")},
                    timeout=300,
                )
            r.raise_for_status()
            return True
        except requests.RequestException as exc:
            log.error("Telegram sendVideo falló: %s", self._safe(exc))
            return False

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        """Quita el relojito del botón que tocaste (y muestra un aviso corto)."""
        try:
            requests.post(self._url("answerCallbackQuery"),
                          data={"callback_query_id": callback_id, "text": text[:190]}, timeout=20)
        except requests.RequestException as exc:
            log.error("Telegram answerCallbackQuery falló: %s", self._safe(exc))

    def delete_message(self, message_id: int) -> bool:
        """Borra un mensaje del bot. Telegram solo lo permite durante las primeras 48 horas."""
        try:
            r = requests.post(self._url("deleteMessage"),
                              data={"chat_id": self.chat_id, "message_id": message_id}, timeout=20)
            return bool(r.json().get("ok"))
        except (requests.RequestException, ValueError) as exc:
            log.error("Telegram deleteMessage falló: %s", self._safe(exc))
            return False

    def edit_caption(self, message_id: int, caption: str, reply_markup: dict | None = None) -> None:
        """Cambia el texto del clip. Sin reply_markup, se quitan los botones."""
        data = {
            "chat_id": self.chat_id, "message_id": message_id, "caption": caption[:1000],
            "reply_markup": json.dumps(reply_markup or {"inline_keyboard": []}),
        }
        try:
            requests.post(self._url("editMessageCaption"), data=data, timeout=20)
        except requests.RequestException as exc:
            log.error("Telegram editMessageCaption falló: %s", self._safe(exc))

def redact(text: str, token: str) -> str:
    return text.replace(token, "<TOKEN>") if token else text


def review_buttons(clip_name: str) -> dict:
    """Botones ✅ / ❌ que van debajo de cada clip."""
    return {"inline_keyboard": [[
        {"text": "✅ A TikTok (borrador)", "callback_data": f"ok:{clip_name}"},
        {"text": "❌ Borrar", "callback_data": f"no:{clip_name}"},
    ]]}


def find_chat_id(token: str) -> list[tuple[str, str]]:
    """Devuelve (chat_id, nombre) de quienes le han escrito al bot."""
    r = requests.get(API.format(token=token, method="getUpdates"), timeout=20)
    r.raise_for_status()
    found = {}
    for upd in r.json().get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            found[str(chat["id"])] = chat.get("first_name") or chat.get("title") or ""
    return list(found.items())
