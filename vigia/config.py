"""Carga la configuración desde un archivo .env (sin dependencias externas)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_env_file(path: Path) -> None:
    """Lee líneas CLAVE=valor y las pone en os.environ (sin sobrescribir las existentes)."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _get(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _get_int(key: str, default: int) -> int:
    value = _get(key)
    return int(value) if value else default


def _get_float(key: str, default: float) -> float:
    value = _get(key)
    return float(value) if value else default


def _get_bool(key: str, default: bool) -> bool:
    value = _get(key).lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "si", "sí", "on"}


@dataclass
class Config:
    youtube_url: str
    telegram_token: str
    telegram_chat_id: str

    # Grabadora
    buffer_minutes: int = 15
    segment_seconds: int = 6
    max_height: int = 720
    work_dir: Path = Path("data")

    # Detector
    bucket_seconds: int = 10
    baseline_minutes: int = 10
    sensitivity: float = 2.5
    paid_weight: float = 8.0
    keyword_weight: float = 3.0
    keywords: list[str] = field(default_factory=list)
    cooldown_seconds: int = 180
    viewer_jump_pct: float = 12.0
    viewer_poll_seconds: int = 90

    # Clips
    clip_pre_seconds: int = 90
    clip_post_seconds: int = 45
    subtitles: bool = True
    whisper_model: str = "small"
    language: str = "es"
    clip_keep_days: float = 2.0
    hashtags: str = ""
    crop_bottom_pct: float = 0.0
    max_clips_per_hour: int = 6
    cookies_browser: str = ""

    # TikTok (opcional: botón ✅ = subir a borradores)
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_redirect_uri: str = ""

    @property
    def buffer_dir(self) -> Path:
        return self.work_dir / "buffer"

    @property
    def clips_dir(self) -> Path:
        return self.work_dir / "clips"

    @property
    def log_file(self) -> Path:
        return self.work_dir / "vigia.log"


DEFAULT_KEYWORDS = (
    "pelea,pleito,golpe,se pelearon,traicion,traición,nominad,expulsad,eliminad,"
    "llorando,llora,grito,gritos,beso,se besaron,omg,noo,nooo,que paso,qué pasó,"
    "😱,😳,🔥,💀,🤯,😭"
)


def load_config(env_path: str | Path = ".env") -> Config:
    _load_env_file(Path(env_path))

    # KEYWORDS se SUMA a la lista de siempre (pelea, beso, 😱…); no la reemplaza.
    raw = DEFAULT_KEYWORDS + "," + _get("KEYWORDS")
    keywords = list(dict.fromkeys(k.strip().lower() for k in raw.split(",") if k.strip()))

    cfg = Config(
        youtube_url=_get("YOUTUBE_URL"),
        telegram_token=_get("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_get("TELEGRAM_CHAT_ID"),
        buffer_minutes=_get_int("BUFFER_MINUTES", 15),
        segment_seconds=_get_int("SEGMENT_SECONDS", 6),
        max_height=_get_int("MAX_HEIGHT", 720),
        work_dir=Path(_get("WORK_DIR", "data")).expanduser(),
        bucket_seconds=_get_int("BUCKET_SECONDS", 10),
        baseline_minutes=_get_int("BASELINE_MINUTES", 10),
        sensitivity=_get_float("SENSITIVITY", 2.5),
        paid_weight=_get_float("PAID_WEIGHT", 8.0),
        keyword_weight=_get_float("KEYWORD_WEIGHT", 3.0),
        keywords=keywords,
        cooldown_seconds=_get_int("COOLDOWN_SECONDS", 180),
        viewer_jump_pct=_get_float("VIEWER_JUMP_PCT", 12.0),
        viewer_poll_seconds=_get_int("VIEWER_POLL_SECONDS", 90),
        clip_pre_seconds=_get_int("CLIP_PRE_SECONDS", 90),
        clip_post_seconds=_get_int("CLIP_POST_SECONDS", 45),
        subtitles=_get_bool("SUBTITLES", True),
        whisper_model=_get("WHISPER_MODEL", "small"),
        language=_get("LANGUAGE", "es"),
        clip_keep_days=_get_float("CLIP_KEEP_DAYS", 2.0),
        hashtags=_get("HASHTAGS"),
        crop_bottom_pct=_get_float("CROP_BOTTOM_PCT", 0.0),
        max_clips_per_hour=_get_int("MAX_CLIPS_PER_HOUR", 6),
        cookies_browser=_get("YOUTUBE_COOKIES_FROM_BROWSER"),
        tiktok_client_key=_get("TIKTOK_CLIENT_KEY"),
        tiktok_client_secret=_get("TIKTOK_CLIENT_SECRET"),
        tiktok_redirect_uri=_get("TIKTOK_REDIRECT_URI"),
    )
    return cfg


def validate(cfg: Config, need_youtube: bool = True, need_telegram: bool = True) -> list[str]:
    errors = []
    if need_youtube and not cfg.youtube_url:
        errors.append("Falta YOUTUBE_URL en .env")
    if need_telegram and not cfg.telegram_token:
        errors.append("Falta TELEGRAM_BOT_TOKEN en .env")
    if need_telegram and not cfg.telegram_chat_id:
        errors.append("Falta TELEGRAM_CHAT_ID en .env (corre: python -m vigia telegram-setup)")
    if cfg.clip_pre_seconds + cfg.clip_post_seconds > cfg.buffer_minutes * 60 - 60:
        errors.append("El clip es más largo que el búfer; sube BUFFER_MINUTES")
    return errors
