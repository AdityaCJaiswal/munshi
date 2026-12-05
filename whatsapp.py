"""Everything that talks to Meta's WhatsApp Cloud API. Nothing else in the app does."""
import hashlib
import hmac

import httpx

import config
from config import log

_API = f"https://graph.facebook.com/{config.GRAPH_API_VERSION}"
_MESSAGES = f"{_API}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages"
_http = httpx.Client(
    timeout=20,
    follow_redirects=True,
    headers={"Authorization": f"Bearer {config.WHATSAPP_TOKEN}"},
)


def signature_ok(raw_body: bytes, header: str | None) -> bool:
    """True if Meta signed these exact bytes with our app secret."""
    digest = hmac.new(config.WHATSAPP_APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}".encode(), (header or "").encode())


def parse(payload: dict) -> tuple[list[dict], list[dict]]:
    """Flattens a webhook payload into (messages, delivery statuses of messages we sent).

    One POST can carry several entries, changes and messages, so this walks all of them.
    """
    messages, statuses = [], []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            names = {c.get("wa_id"): c.get("profile", {}).get("name", "") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                kind = m.get("type", "")
                media = m.get(kind, {}) if kind in ("audio", "image") else {}
                button = m.get("interactive", {}).get("button_reply", {}) if kind == "interactive" else {}
                messages.append({
                    "id": m.get("id", ""),
                    "from": m.get("from", ""),  # can be absent for users who hide their number
                    "name": names.get(m.get("from"), ""),
                    "type": kind,
                    "text": m.get("text", {}).get("body", "") or media.get("caption", ""),
                    "media_id": media.get("id", ""),
                    # WhatsApp sends "audio/ogg; codecs=opus"; Gemini wants the bare type.
                    "mime_type": media.get("mime_type", "").split(";")[0].strip(),
                    "button_id": button.get("id", ""),
                })
            statuses += value.get("statuses", [])
    return messages, statuses


def _send(body: dict) -> None:
    response = _http.post(_MESSAGES, json={"messaging_product": "whatsapp", "recipient_type": "individual", **body})
    if response.is_error:
        log("whatsapp_send_failed", severity="ERROR", status=response.status_code, body=response.text[:500])
        response.raise_for_status()


def send_text(to: str, text: str) -> None:
    _send({"to": to, "type": "text", "text": {"body": text[:4096]}})


def send_buttons(to: str, text: str, buttons: list[tuple[str, str]]) -> None:
    """Sends up to 3 reply buttons, each an (id, title) pair. Meta caps a title at 20 characters."""
    rows = [{"type": "reply", "reply": {"id": button_id, "title": title[:20]}} for button_id, title in buttons[:3]]
    _send({
        "to": to,
        "type": "interactive",
        "interactive": {"type": "button", "body": {"text": text[:1024]}, "action": {"buttons": rows}},
    })


def typing(message_id: str) -> None:
    """Shows blue ticks and "typing…" while the reply is prepared. Cosmetic, so failures are ignored."""
    try:
        _http.post(_MESSAGES, json={
            "messaging_product": "whatsapp",
            "status": "read",
            "message_id": message_id,
            "typing_indicator": {"type": "text"},
        })
    except httpx.HTTPError:
        pass


def download(media_id: str) -> bytes:
    """Fetches a voice note or photo: first its temporary URL (valid 5 minutes), then the bytes."""
    meta = _http.get(f"{_API}/{media_id}")
    meta.raise_for_status()
    blob = _http.get(meta.json()["url"])
    blob.raise_for_status()
    return blob.content
