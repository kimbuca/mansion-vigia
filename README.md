# 👁️ Vigía: detector de momentos virales en vivo

Vigila una transmisión de YouTube 24/7 y, cuando detecta un momento fuerte (el chat explota, llueven superchats o se disparan los espectadores), **corta el clip, lo pasa a vertical 9:16, le pone subtítulos y te lo manda a Telegram**. También puedes pedirle un clip desde el celular con `/clip`.

```
YouTube en vivo ──► Grabadora (búfer de 15 min en pedazos de 6 s)
      │
      ├──► Chat (mensajes + superchats) ──┐
      └──► Espectadores en vivo ──────────┴──► Detector de picos
                                                   │
                     Telegram /clip ───────────────┤
                                                   ▼
                       Cortador: recorte → 9:16 con fondo difuminado → subtítulos (Whisper)
                                                   │
                                                   ▼
                                        📲 Telegram: clip listo
```

---

## Instalación en macOS (unos 30 min)

### 1. Programas base
Abre **Terminal** y pega esto:

```bash
# Homebrew (si no lo tienes)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

brew install python@3.12 ffmpeg-full deno   # "-full" trae subtítulos; deno lo necesita yt-dlp
```

### 2. El proyecto
Descomprime el zip en tu carpeta de usuario y luego:

```bash
cd ~/vigia-mansion
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
chmod +x run.sh
cp .env.example .env
```

### 3. Telegram
1. En Telegram busca **@BotFather** → `/newbot` → ponle nombre → te da un **token**.
2. Abre `.env` (`open -e .env`) y pega el token en `TELEGRAM_BOT_TOKEN=`.
3. Pon el link del en vivo de La Mansión VIP en `YOUTUBE_URL=`.
4. Corre `python -m vigia telegram-setup`, mándale "hola" a tu bot y copia el `TELEGRAM_CHAT_ID` que te sale en `.env`.

### 4. Revisar que todo jale
```bash
python -m vigia check
```
Todo debe salir ✅ y te debe llegar un mensaje a Telegram.

### 5. Clip de prueba
```bash
python -m vigia test-clip
```
Graba unos 60 s y te manda un clip vertical con subtítulos. La primera vez tarda más porque Whisper descarga su modelo (~500 MB).

### 6. Arrancarlo 24/7 🚀
```bash
./run.sh
```
- Deja la Terminal abierta. `run.sh` evita que la Mac se duerma y reinicia el vigía si se cae.
- Conecta la Mac al **cargador** y, si puedes, a internet por **cable**.
- Tapa cerrada = la Mac se duerme (a menos que tenga monitor externo). Déjala abierta con el brillo al mínimo.

---

## Uso desde Telegram

| Comando | Qué hace |
|---|---|
| `/clip` | Clip de los últimos 90 s (para cuando ves algo en vivo) |
| `/clip 120` | Clip de los últimos 120 s |
| `/estado` | ¿Está grabando? ¿Llega el chat? Espectadores, clips hechos |
| `/top` · `/top 10` | De quién habla el chat: palabras clave más mencionadas en los últimos 5 (o 10) min |

Debajo de cada clip vienen dos botones: **✅** lo sube a tus borradores de TikTok y **❌** lo borra de la Mac. Los clips se borran solos de la Mac a los 2 días (`CLIP_KEEP_DAYS`). Cómo conectar TikTok y el flujo completo: **[FLOW.md](FLOW.md)**.

Avisos automáticos:
- 🚨 **Pico detectado**, y ~2 min después llega el 🎬 **clip**.
- ⚠️ Si se cae la grabación o el chat.

---

## Ajustar la sensibilidad (mañana en la prueba)

En `.env`:

| Problema | Qué cambiar |
|---|---|
| Avisa demasiado (momentos aburridos) | Sube `SENSITIVITY` (2.5 → 3.5) o `COOLDOWN_SECONDS` |
| Se le pasan momentos | Baja `SENSITIVITY` (2.5 → 2.0) |
| Al clip le falta el inicio | Sube `CLIP_PRE_SECONDS` |
| Los subtítulos tardan mucho | `WHISPER_MODEL=base` |
| Subtítulos con errores | `WHISPER_MODEL=medium` (más lento) |

Agrega los **nombres de los participantes** en `KEYWORDS` para que cuenten más.

Después de cada cambio: `Ctrl+C` y otra vez `./run.sh`.

---

## Problemas comunes

- **"Sign in to confirm you're not a bot"**: YouTube bloqueó la descarga. Actualiza yt-dlp (`pip install -U yt-dlp`). Si sigue, agrega tus cookies de Chrome (pregúntale a Claude cómo).
- **No llega el chat**: `pip install -U "yt-dlp[default]"` (el chat también se lee con yt-dlp). Si YouTube cambió algo y sigue sin jalar, el vigía sigue funcionando con espectadores y `/clip`.
- **Todo dejó de funcionar de repente**: casi siempre se arregla con `pip install -U "yt-dlp[default]"`.
- **Logs**: `data/vigia.log`.

---

## Pruebas

```bash
pytest -q
```

---

## About (English)

**Vigía** is a real-time highlight detection pipeline for 24/7 YouTube livestreams (1.5M+ concurrent viewers).

- **Ingest:** `yt-dlp` → `ffmpeg` segment muxer, writing a rolling 15-minute ring buffer of 6-second MPEG-TS segments with automatic reconnection.
- **Signals:** live chat message rate, Super Chat volume and weighted keywords, aggregated into 10 s buckets and compared against a rolling median baseline. Concurrent-viewer jumps are a second trigger. Cooldown and warm-up prevent alert storms.
- **Clip generation:** frame-accurate trimming, 16:9 → 9:16 reframing with a blurred background, word-level captions from local Whisper (`faster-whisper`), and adaptive CRF so the output stays under Telegram's upload limit.
- **Delivery & control:** Telegram bot for alerts and remote commands (`/clip`, `/estado`), plus health checks for ingest and chat.
- **Engineering:** threaded producer/consumer design, a pure, unit-tested detector, and ffmpeg integration tests on synthetic video.

Stack: Python, ffmpeg, yt-dlp, faster-whisper, Telegram Bot API, pytest.
