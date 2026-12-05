"""Sends through whichever chat app the customer is on, so flows.py never has to know.

An ID that starts with "tg" belongs to Telegram; anything else is a WhatsApp number or ID.
"""
import telegram
import whatsapp


def _app(target: str):
    """The module to use, and the ID as that app knows it."""
    return (telegram, target[2:]) if target.startswith("tg") else (whatsapp, target)


def send_text(to: str, text: str) -> None:
    app, to = _app(to)
    app.send_text(to, text)


def send_buttons(to: str, text: str, buttons: list[tuple[str, str]]) -> None:
    app, to = _app(to)
    app.send_buttons(to, text, buttons)


def typing(message_id: str) -> None:
    app, message_id = _app(message_id)
    app.typing(message_id)


def download(media_id: str) -> bytes:
    app, media_id = _app(media_id)
    return app.download(media_id)
