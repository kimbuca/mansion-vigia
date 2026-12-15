import json

from vigia.youtube import parse_chat_line


def line(item):
    return json.dumps({"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": item}}]}})


def test_mensaje_normal_con_emoji():
    raw = line({"liveChatTextMessageRenderer": {
        "timestampUsec": "1795024774139177",
        "message": {"runs": [{"text": "ya se pelearon "}, {"emoji": {"emojiId": "😱", "shortcuts": [":scream:"]}}]},
    }})
    assert parse_chat_line(raw) == [("ya se pelearon 😱", False, 1795024774.139177)]


def test_superchat_cuenta_como_pagado_y_emoji_personalizado():
    raw = line({"liveChatPaidMessageRenderer": {
        "timestampUsec": "1",
        "message": {"runs": [{"emoji": {"emojiId": "UCx/abc", "isCustomEmoji": True, "shortcuts": [":yt:"]}}]},
    }})
    [(text, paid, _)] = parse_chat_line(raw)
    assert paid and ":yt:" in text


def test_lineas_raras_no_truenan():
    assert parse_chat_line("no es json") == []
    assert parse_chat_line(json.dumps({"replayChatItemAction": {"actions": [{"addLiveChatTickerItemAction": {}}]}})) == []


def test_cookies_del_navegador_llegan_a_yt_dlp():
    from vigia import youtube

    try:
        youtube.use_browser_cookies("chrome:Profile 2")
        assert youtube.ytdlp_cookie_args() == ["--cookies-from-browser", "chrome:Profile 2"]
        assert youtube._ydl_cookie_opts() == {"cookiesfrombrowser": ("chrome", "Profile 2", None, None)}
    finally:
        youtube.use_browser_cookies("")
    assert youtube.ytdlp_cookie_args() == [] and youtube._ydl_cookie_opts() == {}
    assert youtube.is_bot_block("Sign in to confirm you’re not a bot")
