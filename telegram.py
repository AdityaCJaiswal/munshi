"""Everything that talks to the Telegram Bot API: the shop's second chat app.

A Telegram customer's ID is "tg" + their chat ID, so the rest of the app treats them like any
phone number. chat.py strips the "tg" before calling the functions below.
"""
import hashlib

import httpx

import config
from config import log

_API = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
_FILES = f"https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}"
_http = httpx.Client(timeout=20)

# Telegram repeats this in a header on every webhook call. Derived from the bot token, which only
# Telegram and this app know, so there is no second secret to configure.
WEBHOOK_SECRET = hashlib.sha256(config.TELEGRAM_BOT_TOKEN.encode()).hexdigest()


def parse(update: dict) -> list[dict]:
    """Turns one Telegram update into the message shape whatsapp.parse produces."""
    tap = update.get("callback_query") or {}
    m = tap.get("message") or update.get("message")
    if not m or m["chat"]["type"] != "private":
        return []
    chat = m["chat"]["id"]
    voice = {} if tap else m.get("voice") or m.get("audio") or {}
    photo = {} if tap else (m.get("photo") or [{}])[-1]  # sizes come smallest first
    media = voice or photo
    text = "" if tap else m.get("text") or m.get("caption") or ""
    return [{
        "id": f"tg{chat}_{update['update_id']}",
        "from": f"tg{chat}",
        "name": (tap or m).get("from", {}).get("first_name", ""),
        "type": "interactive" if tap else "audio" if voice else "image" if photo else "text" if text else "other",
        "text": "Hi" if text == "/start" else text,  # what Telegram sends when someone opens the bot
        "media_id": f"tg{media['file_id']}" if media else "",
        "mime_type": voice.get("mime_type", "audio/ogg") if voice else "image/jpeg" if photo else "",
        "button_id": tap.get("data", ""),
    }]


def _call(method: str, **body) -> dict:
    response = _http.post(f"{_API}/{method}", json=body)
    if response.is_error:
        log("telegram_failed", severity="ERROR", method=method, status=response.status_code, body=response.text[:300])
        # Raised by hand: httpx's own error message contains the URL, and the URL contains the bot token.
        raise RuntimeError(f"Telegram {method} failed with {response.status_code}")
    return response.json()["result"]


def connect(url: str) -> str:
    """Tells Telegram to deliver this bot's messages to url. Run once per service; returns the bot's username."""
    _call("setWebhook", url=url, secret_token=WEBHOOK_SECRET, allowed_updates=["message", "callback_query"])
    return _call("getMe")["username"]


def send_text(chat: str, text: str) -> None:
    _call("sendMessage", chat_id=chat, text=text[:4096])


def send_buttons(chat: str, text: str, buttons: list[tuple[str, str]]) -> None:
    """Buttons under the message, each an (id, title) pair. Telegram caps an id at 64 bytes."""
    row = [{"text": title, "callback_data": button_id} for button_id, title in buttons]
    _call("sendMessage", chat_id=chat, text=text[:4096], reply_markup={"inline_keyboard": [row]})


def typing(message_id: str) -> None:
    """Shows "typing…" while the reply is prepared. Cosmetic, so failures are ignored.

    A message ID here is "<chat ID>_<update ID>", which is how the chat is found again.
    """
    try:
        _http.post(f"{_API}/sendChatAction", json={"chat_id": message_id.partition("_")[0], "action": "typing"})
    except httpx.HTTPError:
        pass


def download(file_id: str) -> bytes:
    """Fetches a voice note or photo: first where it is stored, then the bytes."""
    response = _http.get(f"{_FILES}/{_call('getFile', file_id=file_id)['file_path']}")
    if response.is_error:
        raise RuntimeError(f"Telegram file download failed with {response.status_code}")
    return response.content


if __name__ == "__main__":  # python telegram.py
    person = {"id": 42, "first_name": "Asha"}
    private = {"id": 42, "type": "private"}
    text, = parse({"update_id": 7, "message": {"from": person, "chat": private, "text": "/start"}})
    assert (text["id"], text["from"], text["name"], text["type"], text["text"]) == ("tg42_7", "tg42", "Asha", "text", "Hi")
    note, = parse({"update_id": 8, "message": {"from": person, "chat": private,
                                               "voice": {"file_id": "abc", "mime_type": "audio/ogg"}}})
    assert (note["type"], note["media_id"], note["mime_type"], note["text"]) == ("audio", "tgabc", "audio/ogg", "")
    tap, = parse({"update_id": 9, "callback_query": {"id": "1", "from": person, "data": "confirm:b1",
                                                     "message": {"from": {"id": 1, "first_name": "Bot"}, "chat": private, "text": "Reminder"}}})
    assert (tap["type"], tap["button_id"], tap["name"], tap["text"]) == ("interactive", "confirm:b1", "Asha", "")
    assert parse({"update_id": 10, "message": {"from": person, "chat": {"id": -5, "type": "group"}, "text": "hi"}}) == []
    assert parse({"update_id": 11, "edited_message": {}}) == []
    print("telegram: all checks passed")
