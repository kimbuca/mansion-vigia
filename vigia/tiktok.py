"""Sube clips a tus BORRADORES de TikTok (Content Posting API, modo "upload").

El video llega a la bandeja de TikTok (notificaciones) y tú lo terminas en la app:
gancho, música, hashtags y publicar. Nada se publica solo.

Para conectarlo hay que entrar una vez con tu cuenta (python -m vigia tiktok-login).
El token se guarda en data/tiktok_token.json y se renueva solo.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests

log = logging.getLogger(__name__)

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
API_BASE = "https://open.tiktokapis.com"
SCOPES = "user.info.basic,video.upload"

# Estados de /status/fetch/
DONE_STATUSES = {"SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"}


class TikTokError(RuntimeError):
    pass


def _is_local(redirect_uri: str) -> bool:
    host = urlparse(redirect_uri).hostname or ""
    return host in {"localhost", "127.0.0.1"}


class TikTok:
    def __init__(self, client_key: str, client_secret: str, redirect_uri: str, data_dir: Path):
        self.client_key = client_key
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.token_file = data_dir / "tiktok_token.json"
        self.pending_file = data_dir / "tiktok_login_pendiente.json"
        self._lock = threading.Lock()

    # ---- estado ---------------------------------------------------------
    @property
    def configured(self) -> bool:
        return bool(self.client_key and self.client_secret and self.redirect_uri)

    @property
    def logged_in(self) -> bool:
        return self.token_file.exists()

    # ---- login (una sola vez) ------------------------------------------
    def start_login(self) -> str:
        """Devuelve el link para autorizar. Guarda state/verifier para el segundo paso."""
        state = secrets.token_urlsafe(16)
        params = {
            "client_key": self.client_key,
            "scope": SCOPES,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "state": state,
        }
        pending = {"state": state}
        if _is_local(self.redirect_uri):
            # Las apps de escritorio (redirect a localhost) usan PKCE; TikTok pide el SHA-256 en hex.
            verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
            params["code_challenge"] = hashlib.sha256(verifier.encode()).hexdigest()
            params["code_challenge_method"] = "S256"
            pending["verifier"] = verifier
        self.pending_file.parent.mkdir(parents=True, exist_ok=True)
        self.pending_file.write_text(json.dumps(pending), encoding="utf-8")
        return f"{AUTH_URL}?{urlencode(params)}"

    def finish_login(self, redirected_url: str) -> dict:
        """Recibe la URL a la que TikTok te mandó (con ?code=...) y guarda el token."""
        if not self.pending_file.exists():
            raise TikTokError("Primero corre: python -m vigia tiktok-login")
        pending = json.loads(self.pending_file.read_text(encoding="utf-8"))
        query = parse_qs(urlparse(redirected_url.strip()).query)
        if "error" in query:
            raise TikTokError(f"TikTok no autorizó: {query.get('error_description', query['error'])[0]}")
        code = (query.get("code") or [""])[0]
        if not code:
            raise TikTokError("Esa URL no trae ?code=…  Copia la dirección completa a la que te mandó TikTok.")
        if (query.get("state") or [""])[0] != pending["state"]:
            raise TikTokError("El link no coincide con el último login. Vuelve a correr tiktok-login.")
        data = {
            "client_key": self.client_key,
            "client_secret": self.client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": self.redirect_uri,
        }
        if pending.get("verifier"):
            data["code_verifier"] = pending["verifier"]
        token = self._token_request(data)
        self.pending_file.unlink(missing_ok=True)
        return token

    # ---- token ----------------------------------------------------------
    def _token_request(self, data: dict) -> dict:
        r = requests.post(
            f"{API_BASE}/v2/oauth/token/", data=data, timeout=30,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        body = r.json() if r.content else {}
        if r.status_code != 200 or "access_token" not in body:
            raise TikTokError(f"Token de TikTok falló: {body.get('error_description') or body.get('error') or r.text[:300]}")
        now = time.time()
        body["expires_at"] = now + int(body.get("expires_in", 0))
        body["refresh_expires_at"] = now + int(body.get("refresh_expires_in", 0))
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(json.dumps(body), encoding="utf-8")
        self.token_file.chmod(0o600)
        return body

    def access_token(self) -> str:
        with self._lock:
            if not self.token_file.exists():
                raise TikTokError("TikTok no está conectado. Corre: python -m vigia tiktok-login")
            tok = json.loads(self.token_file.read_text(encoding="utf-8"))
            if time.time() < tok.get("expires_at", 0) - 300:
                return tok["access_token"]
            if time.time() > tok.get("refresh_expires_at", 0):
                raise TikTokError("El permiso de TikTok venció. Corre otra vez: python -m vigia tiktok-login")
            log.info("Renovando token de TikTok")
            tok = self._token_request({
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": tok["refresh_token"],
            })
            return tok["access_token"]

    def _api(self, path: str, payload: dict) -> dict:
        r = requests.post(
            f"{API_BASE}{path}", json=payload, timeout=30,
            headers={"Authorization": f"Bearer {self.access_token()}",
                     "Content-Type": "application/json; charset=UTF-8"},
        )
        body = r.json() if r.content else {}
        err = body.get("error") or {}
        if r.status_code != 200 or err.get("code", "ok") != "ok":
            raise TikTokError(f"TikTok: {err.get('message') or err.get('code') or r.text[:300]}")
        return body.get("data") or {}

    # ---- subir ----------------------------------------------------------
    def upload_draft(self, path: Path) -> str:
        """Sube el video a la bandeja de borradores. Devuelve el publish_id."""
        size = path.stat().st_size
        # Los clips pesan < 49 MB (límite de Telegram), así que cabe en un solo pedazo (máx. 64 MB).
        data = self._api("/v2/post/publish/inbox/video/init/", {
            "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                            "chunk_size": size, "total_chunk_count": 1},
        })
        publish_id, upload_url = data.get("publish_id"), data.get("upload_url")
        if not publish_id or not upload_url:
            raise TikTokError(f"Respuesta rara de TikTok: {data}")
        with path.open("rb") as fh:
            r = requests.put(
                upload_url, data=fh, timeout=600,
                headers={"Content-Type": "video/mp4", "Content-Length": str(size),
                         "Content-Range": f"bytes 0-{size - 1}/{size}"},
            )
        if r.status_code not in (200, 201):
            raise TikTokError(f"La subida a TikTok falló ({r.status_code}): {r.text[:300]}")
        return publish_id

    def status(self, publish_id: str) -> dict:
        return self._api("/v2/post/publish/status/fetch/", {"publish_id": publish_id})

    def wait_until_in_inbox(self, publish_id: str, timeout: float = 180, every: float = 5) -> None:
        deadline = time.time() + timeout
        while True:
            st = self.status(publish_id)
            status = st.get("status", "")
            if status in DONE_STATUSES:
                return
            if status == "FAILED":
                raise TikTokError(f"TikTok rechazó el video: {st.get('fail_reason', 'sin motivo')}")
            if time.time() > deadline:
                raise TikTokError(f"TikTok sigue procesando ({status}). Revisa tu bandeja en un rato.")
            time.sleep(every)
