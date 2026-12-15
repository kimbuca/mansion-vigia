# How Vigía works, start to finish

This guide explains, in plain language, what happens from the moment something exciting happens on the La Mansión VIP stream to the moment a clip sits in your TikTok drafts.

```
 YouTube live stream
        │
        ▼
 ① Recorder ── keeps the last 15 min on your Mac (6-second pieces)
        │
 ② Detector ── watches chat, Super Chats and viewer count
        │        (or you send /clip from Telegram)
        ▼
 ③ Clipper ── cuts the moment → vertical 9:16 (captions are added in TikTok)
        │
        ▼
 ④ Telegram ── the clip arrives on your phone with two buttons
        │
        ├── ❌  Delete → the clip is erased from your Mac. Done.
        │
        └── ✅  TikTok → the clip goes to your TikTok drafts
                        │
                        ▼
              ⑤ You open TikTok → add hook, music, hashtags → Post
```

Nothing is ever posted publicly by itself. **You always make the final decision in the TikTok app.**

---

## Step by step

### ① Recording (always on)
- Vigía downloads the live stream continuously at 720p and saves it in 6-second pieces in `data/buffer/`.
- It keeps only the **last 15 minutes**. Older pieces are deleted every 30 seconds, so this folder never goes over about 350 MB.
- If the stream or internet drops, it retries every 10 seconds. If it stays down, Telegram warns you: ⚠️ *"La grabadora no está guardando video"*.

### ② Spotting a moment
Vigía decides something is happening when:
- **Chat explodes**: messages per 10 seconds jump well above normal (`SENSITIVITY`, default 2.5× normal). Super Chats and keywords (fight, kiss, 😱, housemates' names…) count extra.
- **Viewers jump** *(off by default)*: the live viewer count rises by `VIEWER_JUMP_PCT`. Checking viewers means reloading YouTube's page over and over, which risks a "not a bot" block, so it's off (`VIEWER_POLL_SECONDS=0`). Set it to `180` to turn it back on.
- **You ask**: you send `/clip` (last 90 s) or `/clip 120` (last 120 s) to the bot.

For the first ~5 minutes after starting, it only **learns** what "normal" looks like and won't alert. After an alert it waits `COOLDOWN_SECONDS` (3 min) before the next one, so you don't get spammed.

When it spots a moment, you get: 🚨 *"15:42:10 – Chat x3.1 sobre lo normal… Clip en camino"*.

### ③ Making the clip (about 1 minute)
1. It waits ~20 seconds so the clip includes what happens **after** the moment.
2. It takes 25 s before + 20 s after, about 45 s total (`CLIP_PRE_SECONDS` / `CLIP_POST_SECONDS`).
3. It turns the video **vertical (1080×1920)**: the video sits in the middle over a blurred copy of itself.
4. Captions are **off** (`SUBTITLES=false`): you add them in TikTok. Set `SUBTITLES=true` to have Whisper burn them in.
5. The finished `.mp4` is saved in `data/clips/`.

### ④ Telegram: you decide
The clip arrives with two buttons:

| Button | What happens |
|---|---|
| **✅ A TikTok (borrador)** | The clip is uploaded to your TikTok drafts. The message updates to ⏳ *uploading…*, then ✅ *in your TikTok drafts*. |
| **❌ Borrar** | The clip is deleted from your Mac right away. The message updates to ❌ *Descartado*. The video stays in Telegram if you ever change your mind. |

- If an upload fails, the message says why and **the buttons come back** so you can try again.
- Tapping a button twice doesn't upload twice.
- Only **your** Telegram chat can press the buttons. Anyone else is ignored.
- Buttons still work after Vigía restarts, as long as the clip is still on the Mac.

### ⑤ Finishing in TikTok
- TikTok sends you a notification (inbox) saying a video is ready to edit.
- Open it, trim it, add your hook text, sound and hashtags, and **Post**.
- TikTok allows only a handful of pending drafts from apps at a time (about 5). Finish or delete drafts regularly so new ones don't fail.

### Automatic cleanup
- Clips are deleted from the Mac **2 days** after they're made (`CLIP_KEEP_DAYS=2`). They stay in Telegram forever.
- Pressing ❌ deletes immediately. Pressing ✅ keeps the local copy until the 2-day cleanup, as a backup.
- Want to keep them longer? Change `CLIP_KEEP_DAYS` in `.env` (`0` = never delete).

---

## How much space, memory and money it uses

| | Amount |
|---|---|
| Recording buffer | ~350 MB max (never grows) |
| Clips | ~5–15 MB each, auto-deleted after 2 days |
| RAM while running | ~1–1.5 GB (mostly Whisper) |
| Internet | ~3 Mbps nonstop ≈ 30 GB/day of download |
| Money | **$0.** Every piece is free (yt-dlp, ffmpeg, Whisper, Telegram, TikTok's API) |

---

## One-time setup: connect TikTok (for the ✅ button)

Until this is done, ✅ just replies *"TikTok no está conectado todavía"* and keeps the clip. ❌ works right away.

**1. Create a TikTok developer app** (free)
1. Go to **developers.tiktok.com** and log in with **the TikTok account you'll post from**.
2. **Manage apps → Connect an app.** Name it something like *Vigía Clips*, pick a category, and add a short description.
3. Add the products **Login Kit** and **Content Posting API**.
4. Under scopes, make sure **`user.info.basic`** and **`video.upload`** are enabled. You don't need "Direct Post".
5. Under Login Kit, choose **Desktop** as the platform and add this redirect URI:
   `http://localhost:8765/callback`
6. Use **Sandbox** mode and add your own TikTok account as a **target/test user**. That lets the app work for you without waiting for TikTok's review.
7. Copy the **Client key** and **Client secret**.

**2. Put them in `.env`**
```
TIKTOK_CLIENT_KEY=your_client_key
TIKTOK_CLIENT_SECRET=your_client_secret
TIKTOK_REDIRECT_URI=http://localhost:8765/callback
```

**3. Log in once**
```bash
cd ~/git/vigia-mansion && source .venv/bin/activate
python -m vigia tiktok-login
```
- A TikTok page opens. Tap **Authorize**.
- TikTok sends you to a `localhost` page that will look broken. **That's expected.**
- Copy the **full address** from the browser bar and run:
```bash
python -m vigia tiktok-login --url "PASTE_THE_ADDRESS_HERE"
```
- You'll see ✅ *TikTok conectado*. The permission renews itself for about a year. Restart `./run.sh` afterwards.

> TikTok's developer site changes its menus from time to time. If a step above doesn't match what you see, ask Claude to walk you through it.

---

## Everyday commands

| Where | Command | What it does |
|---|---|---|
| Terminal | `./run.sh` | Start Vigía 24/7 (keep the Mac plugged in, lid open) |
| Terminal | `Ctrl+C` | Stop it (needed after changing `.env`) |
| Terminal | `python -m vigia check` | Check that everything is installed and the stream responds |
| Terminal | `python -m vigia test-clip` | Record ~1 min and send a test clip |
| Terminal | `python -m vigia tiktok-login` | Connect or reconnect TikTok |
| Telegram | `/clip` · `/clip 120` | Clip the last 90 s / 120 s |
| Telegram | `/estado` | Is it recording? Is chat arriving? Viewers, clips made, top keywords |
| Telegram | `/top` · `/top 10` | Who chat is talking about: most-mentioned keywords in the last 5 (or 10) min, with counts and % of messages |

## Tuning (in `.env`, then restart)

| Problem | Change |
|---|---|
| Too many boring alerts | Raise `SENSITIVITY` (2.5 → 3.5) or `COOLDOWN_SECONDS` |
| Misses good moments | Lower `SENSITIVITY` (2.5 → 2.0) |
| Clip starts too late | Raise `CLIP_PRE_SECONDS` |
| Captions too slow | `WHISPER_MODEL=base` |
| Captions have mistakes | `WHISPER_MODEL=medium` (slower) |
| Moments about specific people | Add their names to `KEYWORDS` (they're **added** to the built-in words like pelea, beso, 😱) |
| Change the hashtags under each clip | Edit `HASHTAGS` (default `#LaMansionVIP2 #LaMansionVIP`) |

## When something goes wrong

| Symptom | Fix |
|---|---|
| "Sign in to confirm you're not a bot" / recording keeps stopping | `pip install -U "yt-dlp[default]"` |
| No chat messages | `pip install -U "yt-dlp[default]"` (chat is read with yt-dlp too; Vigía keeps working with viewers + `/clip` meanwhile) |
| ✅ says the permission expired | Run `python -m vigia tiktok-login` again |
| ✅ fails with a "pending" or "spam" error | Finish or delete the drafts waiting in your TikTok inbox |
| Anything else | Look at `data/vigia.log` or send it to Claude |

## Where things live

| Path | What |
|---|---|
| `.env` | Your settings and secrets (never share this file) |
| `data/buffer/` | Last 15 min of stream |
| `data/clips/` | Finished clips (auto-deleted after 2 days) |
| `data/tiktok_token.json` | Your TikTok permission (private) |
| `data/vigia.log` | Everything Vigía did, with times |
| `vigia/` | The code: `recorder.py` ① · `detector.py` ② · `clipper.py` ③ · `telegram.py` ④ · `tiktok.py` ⑤ · `app.py` ties it together |

---

**A word on TikTok rules:** these clips come from someone else's broadcast. Accounts that repost raw footage get muted or struck faster. Adding your own hook, text or commentary in step ⑤ keeps the account safer and usually performs better.
