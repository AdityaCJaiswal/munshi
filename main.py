"""HTTP routes only. Each route checks who is calling, then hands the work to flows or store."""
import hashlib
import hmac
import json
import traceback
from datetime import datetime, timedelta, timezone

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

import config
import flows
import store
import telegram
import whatsapp

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _same(given: str, expected: str) -> bool:
    """Constant-time comparison for secrets."""
    return hmac.compare_digest(given.encode(), expected.encode())


@app.get("/")
def health():
    return {"ok": True}


# --- WhatsApp ---

@app.get("/webhook")
def verify_webhook(
    mode: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge"),
):
    """Meta's one-time handshake when the callback URL is saved."""
    if mode == "subscribe" and _same(token, config.WHATSAPP_VERIFY_TOKEN):
        return PlainTextResponse(challenge)
    raise HTTPException(403)


@app.post("/webhook")
async def receive_webhook(request: Request, background: BackgroundTasks):
    """Answers Meta at once and does the real work afterwards, so Meta never retries a slow reply."""
    raw = await request.body()
    if not whatsapp.signature_ok(raw, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403)
    messages, statuses = whatsapp.parse(json.loads(raw))
    for status in statuses:
        background.add_task(flows.note_delivery, status)
    for message in messages:
        background.add_task(flows.handle, message)
    return {"ok": True}


# --- Telegram ---

@app.post("/telegram")
async def receive_telegram(request: Request, background: BackgroundTasks,
                           x_telegram_bot_api_secret_token: str = Header("")):
    """Telegram proves itself with the secret we gave it when the webhook was set."""
    if not config.TELEGRAM_BOT_TOKEN or not _same(x_telegram_bot_api_secret_token, telegram.WEBHOOK_SECRET):
        raise HTTPException(403)
    update = await request.json()
    for message in telegram.parse(update):
        background.add_task(flows.handle, message)
    # A button tap is answered in this very response, which stops the spinner on the button.
    tap = update.get("callback_query")
    return {"method": "answerCallbackQuery", "callback_query_id": tap["id"]} if tap else {"ok": True}


# --- tasks: called with the shared secret, by Cloud Scheduler or by hand ---

def _check_task(secret: str) -> None:
    if not _same(secret, config.TASKS_SECRET):
        raise HTTPException(403)


@app.post("/tasks/send-reminders")
def send_reminders(x_tasks_secret: str = Header("")):
    _check_task(x_tasks_secret)
    return {"sent": flows.send_reminders()}


@app.post("/tasks/telegram-webhook")
def connect_telegram(request: Request, x_tasks_secret: str = Header("")):
    """Run once after the first deploy: points the bot at this service. Done from here, not from
    a laptop, because some networks block Telegram's API and Cloud Run's does not."""
    _check_task(x_tasks_secret)
    return {"bot": telegram.connect(f"https://{request.url.hostname}/telegram")}


# --- dashboard: what the owner sees ---

def _check_code(code: str) -> None:
    if not _same(code, config.DASHBOARD_CODE):
        raise HTTPException(403)


def _public_id(customer: str) -> str:
    """Stands in for the phone number or chat ID, so the browser never receives it."""
    return hashlib.sha256(customer.encode()).hexdigest()[:12]


def _masked(customer: str) -> str:
    return "••••" + customer[-4:]


def _clock(moment: datetime) -> str:
    return moment.strftime("%I:%M %p").lstrip("0")


@app.get("/dashboard")
def dashboard():
    return FileResponse("static/dashboard.html")


@app.get("/api/state")
def state(code: str = ""):
    _check_code(code)
    now = store.now()
    today = now.date()
    week = [today + timedelta(days=n) for n in range(8)]
    shop = store.get_shop()
    by_day = {}
    for b in sorted(store.bookings_on([d.isoformat() for d in week]), key=lambda b: (b["date"], b["time"])):
        by_day.setdefault(b["date"], []).append({
            "id": b["id"], "at": b["time"],
            "time": _clock(datetime.strptime(b["time"], "%H:%M")),
            "name": b["customer_name"], "service": b["service"], "status": b["status"],
            "past": b["date"] == today.isoformat() and b["time"] < now.strftime("%H:%M"),
        })
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    conversations = sorted(store.all_conversations(),
                           key=lambda c: c.get("last_inbound_at") or oldest, reverse=True)
    return {
        "shop": shop["name"],
        "now": f"{now:%A} {now.day} {now:%B}, {_clock(now)}",
        # What the owner's own booking form may pick from: the services, and the days this page shows.
        "services": [s["name"] for s in shop["services"]],
        "menu": [{"name": s["name"], "price": s["price"], "minutes": s["duration_min"]} for s in shop["services"]],
        "today": today.isoformat(),
        "until": week[-1].isoformat(),
        # Today always, then only the days of the coming week that have a booking.
        "days": [
            {
                "date": d.isoformat(),
                "label": "Today" if d == today else f"{'Tomorrow' if d == week[1] else f'{d:%A}'}, {d.day} {d:%B}",
                "bookings": by_day.get(d.isoformat(), []),
            }
            for d in week if d == today or d.isoformat() in by_day
        ],
        "conversations": [
            {
                "id": _public_id(c["id"]),
                "name": c.get("name") or "Customer",
                "phone": _masked(c["id"]),
                "telegram": c["id"].startswith("tg"),
                "language": c.get("language", ""),
                "summary": c.get("summary", ""),
                "call_requested": c.get("call_requested", False),
                "needs_attention": c.get("needs_attention", False),
                "ai_paused": c.get("ai_paused", False),
                "delivery_error": c.get("delivery_error", ""),
                "messages": [
                    {"role": m["role"], "text": m["text"],
                     "time": _clock(datetime.fromisoformat(m["ts"])) if m.get("ts") else ""}
                    for m in c.get("messages", [])
                ],
            }
            for c in conversations
        ],
        "unanswered": [
            {"question": u["question"], "phone": _masked(u["customer_phone"]), "when": _clock(u["ts"].astimezone(store.IST))}
            for u in store.unanswered()
        ],
    }


# --- dashboard: what the owner does ---

def _customer(public_id: str) -> str:
    """The customer behind a chat's public ID."""
    # ponytail: scans every conversation to match the public ID. Store the hash as a field
    # and query it when there are thousands of conversations.
    for conversation in store.all_conversations():
        if _public_id(conversation["id"]) == public_id:
            return conversation["id"]
    raise HTTPException(404)


class Pause(BaseModel):
    id: str
    paused: bool


@app.post("/api/pause")
def pause(body: Pause, code: str = ""):
    _check_code(code)
    store.set_paused(_customer(body.id), body.paused)
    return {"ok": True}


class Message(BaseModel):
    id: str
    text: str


@app.post("/api/message")
def message(body: Message, code: str = ""):
    """The owner writes to a customer themselves."""
    _check_code(code)
    customer, text = _customer(body.id), body.text.strip()[:1000]
    if not text:
        raise HTTPException(409, "Write a message first.")
    try:
        flows.owner_message(customer, text)
    except Exception:
        config.log("owner_message_failed", severity="ERROR", error=traceback.format_exc())
        # A fixed sentence: the real error can name internal addresses and IDs, and this page is shown around.
        raise HTTPException(502, "The message could not be sent, so it was not added to the chat.") from None
    return {"ok": True}


class BookingChange(BaseModel):
    """No id: a new booking (name, service, date, time). With an id: a new status, or a new date and time."""
    id: str = ""
    status: str = ""
    name: str = ""
    service: str = ""
    date: str = ""
    time: str = ""


@app.post("/api/booking")
def change_booking(body: BookingChange, code: str = ""):
    """The owner adds, closes or moves a booking. Answers {"told": whether the customer was messaged}."""
    _check_code(code)
    try:
        if not body.id:
            return flows.owner_book(body.name, body.service, body.date, body.time)
        if body.status:
            return flows.owner_status(body.id, body.status)
        return flows.owner_move(body.id, body.date, body.time)
    except flows.Rejected as why:
        raise HTTPException(409, str(why)) from None


class PriceNote(BaseModel):
    text: str = ""


@app.post("/api/services")
def teach_services(body: PriceNote, code: str = ""):
    """The owner adds or reprices services in their own words; Gemini reads the note. Answers {"saved": [...]}."""
    _check_code(code)
    try:
        return flows.owner_services(body.text)
    except flows.Rejected as why:
        raise HTTPException(409, str(why)) from None
