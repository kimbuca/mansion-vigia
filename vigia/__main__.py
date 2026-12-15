"""Uso:
    python -m vigia check            # revisa que todo esté instalado y que el en vivo responda
    python -m vigia telegram-setup   # encuentra tu TELEGRAM_CHAT_ID
    python -m vigia test-clip        # graba 60 s y te manda un clip de prueba
    python -m vigia run              # arranca el vigía 24/7
    python -m vigia tiktok-login     # conecta tu cuenta de TikTok (botón ✅)
"""

from __future__ import annotations

import argparse
import importlib
import logging
import shutil
import sys
import time

from .config import load_config, validate


def setup_logging(log_file) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(log_file, encoding="utf-8")],
    )


def cmd_check(cfg) -> int:
    ok = True
    print("Revisando programas…")
    for exe in ("ffmpeg", "yt-dlp"):
        found = shutil.which(exe)
        print(f"  {'✅' if found else '❌'} {exe}{'' if found else '  →  brew install ' + exe}")
        ok &= bool(found)
    for mod, pip in (("yt_dlp", "yt-dlp"), ("faster_whisper", "faster-whisper"), ("requests", "requests")):
        try:
            importlib.import_module(mod)
            print(f"  ✅ {mod}")
        except ImportError:
            print(f"  ❌ {mod}  →  pip install {pip}")
            ok = False

    for err in validate(cfg):
        print(f"  ❌ {err}")
        ok = False

    if cfg.youtube_url:
        print("Consultando el en vivo…")
        try:
            from .youtube import fetch_live_info

            info = fetch_live_info(cfg.youtube_url)
            print(f"  {'✅' if info['is_live'] else '⚠️ '} {info['title']}")
            print(f"     en vivo: {info['is_live']} | espectadores: {info['viewers']}")
        except Exception as exc:  # noqa: BLE001
            print(f"  ❌ No se pudo leer el video: {exc}")
            ok = False

    if cfg.telegram_token and cfg.telegram_chat_id:
        from .telegram import Telegram

        Telegram(cfg.telegram_token, cfg.telegram_chat_id).send_message("👋 Prueba del vigía: Telegram funciona.")
        print("  📲 Te mandé un mensaje de prueba a Telegram")

    print("\nTodo listo ✅" if ok else "\nArregla lo que tiene ❌ y vuelve a correr: python -m vigia check")
    return 0 if ok else 1


def cmd_telegram_setup(cfg) -> int:
    if not cfg.telegram_token:
        print("Primero pon TELEGRAM_BOT_TOKEN en el archivo .env")
        return 1
    from .telegram import find_chat_id

    print("Mándale cualquier mensaje a tu bot en Telegram (por ejemplo: hola). Esperando…")
    for _ in range(60):
        chats = find_chat_id(cfg.telegram_token)
        if chats:
            for chat_id, name in chats:
                print(f"\n✅ Encontrado: {name}\n   Pon esto en tu .env:\n   TELEGRAM_CHAT_ID={chat_id}")
            return 0
        time.sleep(3)
    print("No llegó ningún mensaje. ¿Le escribiste al bot correcto?")
    return 1


def cmd_test_clip(cfg, seconds: int) -> int:
    errors = validate(cfg)
    if errors:
        print("\n".join(errors))
        return 1
    from .clipper import make_clip
    from .recorder import Recorder
    from .subtitles import Transcriber
    from .telegram import Telegram
    from .youtube import LiveUrlResolver

    resolver = LiveUrlResolver(cfg.youtube_url)
    rec = Recorder(resolver, cfg.buffer_dir, cfg.segment_seconds, cfg.max_height, cfg.buffer_minutes)
    rec.start()
    print(f"Grabando {seconds + 20} s para la prueba…")
    start = time.time() + 10
    time.sleep(seconds + 20)
    rec.stop()
    transcriber = Transcriber(cfg.whisper_model, cfg.language) if cfg.subtitles else None
    print("Haciendo el clip (la primera vez Whisper descarga su modelo, tarda un poco)…")
    path = make_clip(cfg.buffer_dir, cfg.clips_dir, "prueba", start, start + seconds,
                     cfg.segment_seconds, transcriber, crop_bottom_pct=cfg.crop_bottom_pct)
    print(f"✅ Clip: {path}")
    Telegram(cfg.telegram_token, cfg.telegram_chat_id).send_video(path, "🧪 Clip de prueba del vigía")
    print("📲 Enviado a Telegram")
    return 0


def cmd_tiktok_login(cfg, redirected_url: str | None) -> int:
    from .tiktok import TikTok, TikTokError

    tk = TikTok(cfg.tiktok_client_key, cfg.tiktok_client_secret, cfg.tiktok_redirect_uri, cfg.work_dir)
    if not tk.configured:
        print("Faltan TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET o TIKTOK_REDIRECT_URI en .env (ver FLOW.md)")
        return 1
    try:
        if not redirected_url:
            url = tk.start_login()
            print("1) Abre este link, entra con tu cuenta de TikTok y dale \"Autorizar\":\n")
            print(url)
            print("\n2) TikTok te manda a otra página (puede salir en blanco o con error, no importa).")
            print("   Copia la dirección COMPLETA de la barra del navegador y corre:\n")
            print('   python -m vigia tiktok-login --url "PEGA_AQUI_LA_DIRECCION"')
            try:
                import webbrowser

                webbrowser.open(url)
            except Exception:  # noqa: BLE001
                pass
            return 0
        tk.finish_login(redirected_url)
    except TikTokError as exc:
        print(f"❌ {exc}")
        return 1
    print("✅ TikTok conectado. Ahora el botón ✅ de Telegram sube los clips a tus borradores.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vigia", description="Vigía de momentos virales en vivo")
    parser.add_argument("--env", default=".env", help="archivo de configuración (default: .env)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="arranca el vigía 24/7")
    sub.add_parser("check", help="revisa instalación y configuración")
    sub.add_parser("telegram-setup", help="encuentra tu TELEGRAM_CHAT_ID")
    tc = sub.add_parser("test-clip", help="graba unos segundos y manda un clip de prueba")
    tc.add_argument("--seconds", type=int, default=45)
    tl = sub.add_parser("tiktok-login", help="conecta tu cuenta de TikTok para el botón ✅")
    tl.add_argument("--url", help="la dirección a la que te mandó TikTok después de autorizar")
    args = parser.parse_args(argv)

    cfg = load_config(args.env)
    if cfg.cookies_browser:
        from .youtube import use_browser_cookies

        use_browser_cookies(cfg.cookies_browser)

    if args.command == "check":
        return cmd_check(cfg)
    if args.command == "telegram-setup":
        return cmd_telegram_setup(cfg)
    if args.command == "tiktok-login":
        return cmd_tiktok_login(cfg, args.url)

    setup_logging(cfg.log_file)
    if args.command == "test-clip":
        return cmd_test_clip(cfg, args.seconds)
    if args.command in (None, "run"):
        errors = validate(cfg)
        if errors:
            print("\n".join(errors))
            return 1
        from .app import App

        App(cfg).run()
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
