"""What Munshi does with each message: the customer flow, button taps, the owner and reminders.

"phone" below is the customer's ID: a WhatsApp number, or "tg" + a Telegram chat ID.
"""
import json
import threading
import traceback
from collections import defaultdict
from datetime import datetime, timedelta

import chat
import config
import gemini
import slots
import store
from config import log

# ponytail: in-process locks keep one customer's messages in order, which only holds while the
# service runs as exactly one instance. To scale out, use one queue per customer instead.
_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

FALLBACK = "One moment please, I'll reply shortly."
BUTTONS = (("confirm", "Confirm"), ("reschedule", "Reschedule"), ("cancel", "Cancel"))

# Messages sent without Gemini, in the language stored on the conversation.
TEXTS = {
    "en": {
        "reminder": "Reminder: your {service} at {shop} is at {time} today.",
        "confirmed": "Confirmed. See you at {time}!",
        "cancelled": "Your booking has been cancelled.",
        "reschedule": "Sure. Which day and time would suit you?",
    },
    "hi": {
        "reminder": "रिमाइंडर: आज {time} बजे {shop} में आपका {service} है।",
        "confirmed": "पक्का हो गया। {time} बजे मिलते हैं!",
        "cancelled": "आपकी बुकिंग रद्द कर दी गई है।",
        "reschedule": "ठीक है। आपको कौन सा दिन और समय ठीक रहेगा?",
    },
    "mr": {
        "reminder": "आठवण: आज {time} वाजता {shop} मध्ये तुमचे {service} आहे.",
        "confirmed": "नक्की झाले. {time} वाजता भेटूया!",
        "cancelled": "तुमची बुकिंग रद्द केली आहे.",
        "reschedule": "ठीक आहे. तुम्हाला कोणता दिवस आणि वेळ सोयीची आहे?",
    },
    "hinglish": {
        "reminder": "Reminder: aaj {time} baje {shop} mein aapka {service} hai.",
        "confirmed": "Confirm ho gaya. {time} baje milte hain!",
        "cancelled": "Aapki booking cancel ho gayi hai.",
        "reschedule": "Theek hai. Kaunsa din aur time theek rahega?",
    },
}


class Rejected(Exception):
    """Gemini asked for something the server will not do. The text is a note for Gemini."""


def handle(msg: dict) -> None:
    """Entry point for one inbound message. Runs in the background and never raises."""
    phone = msg["from"]
    try:
        if not phone or not msg["id"]:
            log("message_skipped", severity="WARNING", reason="no sender or message id", type=msg["type"])
            return
        if not store.claim_message(msg["id"]):
            return  # the chat app delivered it twice
        log("message_in", id=msg["id"], type=msg["type"], sender_tail=phone[-4:])
        chat.typing(msg["id"])
        with _locks[phone]:
            if msg["type"] == "interactive" and msg["button_id"]:
                _button(msg)
            elif phone == config.OWNER_PHONE:
                _owner(msg)
            else:
                _customer(msg)
    except Exception:
        # The last line of defence: log it, and never leave the customer without an answer.
        log("message_failed", severity="ERROR", id=msg["id"], error=traceback.format_exc())
        if phone:
            try:
                chat.send_text(phone, FALLBACK)
            except Exception:
                pass  # the gateway has already logged it


# --- customer flow ---

def _customer(msg: dict) -> None:
    phone = msg["from"]
    conv = store.get_conversation(phone)
    name = conv["name"] or msg["name"]
    heard = msg["text"] or f"[{msg['type']}]"
    now = store.now()
    if conv["ai_paused"]:  # the owner has taken over: keep the message, send nothing
        store.save_conversation(phone, {
            "name": name, "last_inbound_at": now,
            "messages": conv["messages"] + [_turn("customer", heard)],
        })
        return

    shop = store.get_shop()
    days = [(now.date() + timedelta(days=i)).isoformat() for i in range(7)]
    mine = store.customer_bookings(phone)
    context = _context(shop, now, days, store.bookings_on(days), mine, conv, name)
    media = chat.download(msg["media_id"]) if msg["media_id"] else None
    text = msg["text"]
    if not text and not media:
        text = f"[The customer sent a {msg['type']} message, which you cannot open.]"

    reply = gemini.ask(context, text, media, msg["mime_type"])
    if reply is None:
        chat.send_text(phone, FALLBACK)
        store.save_conversation(phone, {
            "name": name, "last_inbound_at": now, "needs_attention": True,
            "messages": conv["messages"] + [_turn("customer", heard), _turn("assistant", FALLBACK)],
        })
        return

    changes = {}
    final = reply  # the answer the customer actually gets; its language and summary are the ones saved
    try:
        receipt = _apply(reply, phone, name, shop, mine, changes)
        out = f"{reply.reply}\n\n{receipt}" if receipt else reply.reply
    except Rejected as note:
        # Gemini's reply assumed the action would work, so it is not sent. Gemini writes a new
        # one knowing why the server said no; any action in that second answer is ignored.
        log("action_rejected", id=msg["id"], action=reply.action, note=str(note))
        final = gemini.ask(f"{context}\n\nSERVER NOTE: {note}", text, media, msg["mime_type"])
        out = final.reply if final else FALLBACK

    chat.send_text(phone, out)
    if reply.unanswered_question:
        store.add_unanswered(reply.unanswered_question, phone)
    store.save_conversation(phone, {
        "name": name, "last_inbound_at": now, "needs_attention": final is None,
        "messages": conv["messages"] + [_turn("customer", reply.user_text or heard), _turn("assistant", out)],
        **({"language": final.language, "summary": final.summary} if final else {}),
        **changes,
    })


def _apply(reply: gemini.Reply, phone: str, name: str, shop: dict, mine: list[dict], changes: dict) -> str:
    """Performs Gemini's action. Returns a receipt line to add to the reply, or "".

    Raises Rejected, with a note for Gemini, when the action cannot be done.
    """
    if reply.action == "none":
        return ""
    if reply.action == "handover":
        changes.update(ai_paused=True, call_requested=True)
        _alert_owner(f"📞 Call requested by {name or 'a customer'} (••••{phone[-4:]}): {reply.summary}")
        return ""
    if reply.action == "book":
        service = _service(shop, reply.service)
        day, at = _when(reply.date, reply.time)
        booking = _save({
            **store.booking_times(day, at, service["duration_min"]),
            "shop_id": config.SHOP_ID,
            "customer_phone": phone,
            "customer_name": reply.name.strip() or name or "Customer",
            "service": service["name"],
            "created_at": store.now(),
        }, shop)
        _alert_owner("🆕 New booking: " + _line(booking))
        return "✅ " + _line(booking) + _metro(shop)

    booking = _pick(mine, reply.booking_id)
    if reply.action == "cancel":
        store.set_booking_status(booking["id"], "cancelled")
        _alert_owner("❌ Cancelled: " + _line(booking))
        return "❌ " + _line(booking)

    day, at = _when(reply.date, reply.time)  # reschedule
    moved = {**booking, **_save({**store.booking_times(day, at, booking["duration_min"]),
                                 "service": booking["service"]}, shop, booking["id"])}
    _alert_owner("🔁 Moved: " + _line(moved))
    return "✅ " + _line(moved) + _metro(shop)


def _save(fields: dict, shop: dict, booking_id: str | None = None) -> dict:
    """Saves the booking if its slot is still free; otherwise tells Gemini what is free instead."""
    try:
        return {**fields, "id": store.save_booking(fields, booking_id)}
    except store.SlotTaken:
        others = [b for b in store.bookings_on([fields["date"]]) if b["id"] != booking_id]
        free = slots.free_starts(shop, others, fields["duration_min"], fields["date"], store.now())
        options = ", ".join(slots.nearest(free, fields["time"])) or "none"
        raise Rejected(
            f"{fields['time']} on {fields['date']} is not free for {fields['service']}, so nothing was "
            f"saved. Nearest free start times that day: {options}. Tell the customer and offer these."
        ) from None


def _service(shop: dict, wanted: str) -> dict:
    for service in shop["services"]:
        if service["name"].lower() == wanted.strip().lower():
            return service
    offered = ", ".join(s["name"] for s in shop["services"])
    raise Rejected(f"'{wanted}' is not a service of this shop, so nothing was booked. Offered: {offered}.")


def _when(day: str, at: str) -> tuple[str, str]:
    """Normalises Gemini's date and time, e.g. '9:30' -> '09:30'."""
    try:
        return (datetime.strptime(day, "%Y-%m-%d").date().isoformat(),
                datetime.strptime(at, "%H:%M").strftime("%H:%M"))
    except ValueError:
        raise Rejected(f"The date '{day}' or time '{at}' is missing or malformed, so nothing was booked. "
                       "Ask the customer for the day and time.") from None


def _pick(mine: list[dict], booking_id: str) -> dict:
    """The booking Gemini named, checked against this customer's own bookings."""
    for booking in mine:
        if booking["id"] == booking_id:
            return booking
    if len(mine) == 1:
        return mine[0]
    raise Rejected("That booking is not among this customer's upcoming bookings. Ask which one they mean."
                   if mine else "This customer has no upcoming bookings, so nothing was changed.")


def _context(shop: dict, now: datetime, days: list[str], bookings: list[dict],
             mine: list[dict], conv: dict, name: str) -> str:
    """Everything Gemini needs to know for this message, as plain text."""
    slot_lines = []
    for day in days:
        label = f"{datetime.fromisoformat(day):%a} {day}"
        if not slots.opening(shop, day):
            slot_lines.append(f"{label}: closed")
            continue
        per_service = [
            f"{s['name']} {slots.as_ranges(slots.free_starts(shop, bookings, s['duration_min'], day, now)) or 'full'}"
            for s in shop["services"]
        ]
        slot_lines.append(f"{label}: " + " | ".join(per_service))
    keys = ("name", "address", "hours", "services", "faqs", "nearest_station", "walk_minutes")
    profile = json.dumps({k: shop[k] for k in keys if k in shop}, ensure_ascii=False)
    booked = "\n".join(
        f"- id={b['id']}: {b['service']} on {b['date']} at {b['time']} ({b['status']})" for b in mine
    ) or "none"
    history = "\n".join(f"{m['role']}: {m['text']}" for m in conv["messages"]) or "none"
    return (
        f"NOW: {now:%A %Y-%m-%d %H:%M} (Asia/Kolkata)\n\n"
        f"SHOP PROFILE:\n{profile}\n\n"
        "FREE START TIMES:\n" + "\n".join(slot_lines) + "\n\n"
        f"THIS CUSTOMER'S UPCOMING BOOKINGS:\n{booked}\n\n"
        f"CUSTOMER'S PROFILE NAME: {name or 'unknown'}\n"
        f"CONVERSATION SUMMARY: {conv['summary'] or 'none'}\n\n"
        f"LAST MESSAGES:\n{history}"
    )


def _turn(role: str, text: str) -> dict:
    return {"role": role, "text": text, "ts": store.now().isoformat(timespec="seconds")}


def _clock(at: str) -> str:
    return datetime.strptime(at, "%H:%M").strftime("%I:%M %p").lstrip("0")


def _line(booking: dict) -> str:
    """'Haircut · Sat 5 Dec · 6:00 PM · Priya', built from the saved booking so the facts are the server's."""
    when = datetime.fromisoformat(f"{booking['date']}T{booking['time']}")
    return (f"{booking['service']} · {when:%a} {when.day} {when:%b} · "
            f"{_clock(booking['time'])} · {booking['customer_name']}")


def _metro(shop: dict) -> str:
    if not shop.get("nearest_station"):
        return ""
    return f"\n🚇 {shop['nearest_station']} metro, {shop['walk_minutes']} min walk"


def _alert_owner(text: str) -> None:
    """Messages the owner. With no owner phone set, the dashboard is the owner's view."""
    if not config.OWNER_PHONE:
        return
    try:
        chat.send_text(config.OWNER_PHONE, text)
    except Exception:
        pass  # logged by the gateway; the booking itself is saved and shows on the dashboard


# --- button taps: handled in code, never by Gemini ---

def _button(msg: dict) -> None:
    phone = msg["from"]
    action, _, booking_id = msg["button_id"].partition(":")
    booking = store.get_booking(booking_id) if booking_id.isalnum() else None
    # The tap must come from the booking's own customer, and the booking must still be live.
    if not booking or booking["customer_phone"] != phone or booking["status"] not in slots.ACTIVE:
        log("button_ignored", severity="WARNING", id=msg["id"], button=msg["button_id"])
        return
    conv = store.get_conversation(phone)
    texts = TEXTS.get(conv["language"], TEXTS["en"])
    if action == "confirm":
        store.set_booking_status(booking_id, "confirmed")
        out = texts["confirmed"].format(time=_clock(booking["time"]))
    elif action == "cancel":
        store.set_booking_status(booking_id, "cancelled")
        _alert_owner("❌ Cancelled: " + _line(booking))
        out = texts["cancelled"]
    elif action == "reschedule":
        out = texts["reschedule"]  # the customer's next message goes to Gemini, which sees the booking
    else:
        return
    chat.send_text(phone, out)
    tapped = f"[tapped {action} for {booking['service']} at {booking['time']}]"
    store.save_conversation(phone, {
        "last_inbound_at": store.now(),
        "messages": conv["messages"] + [_turn("customer", tapped), _turn("assistant", out)],
    })


# --- owner: any message gets today's bookings ---

def _owner(msg: dict) -> None:
    today = store.now().date().isoformat()
    rows = sorted((b for b in store.bookings_on([today]) if b["status"] in slots.ACTIVE), key=lambda b: b["time"])
    lines = [f"{_clock(b['time'])}  {b['customer_name']} - {b['service']} ({b['status']})" for b in rows]
    chat.send_text(msg["from"], "Aaj ki bookings:\n" + "\n".join(lines) if lines else "Aaj koi booking nahi hai.")


# --- reminders: called every minute by Cloud Scheduler ---

def send_reminders() -> int:
    sent = 0
    shop = store.get_shop()
    for booking in store.due_reminders(config.REMINDER_LEAD_MINUTES):
        if not store.claim_reminder(booking["id"]):
            continue  # another run got there first
        try:
            language = store.get_conversation(booking["customer_phone"])["language"]
            text = TEXTS.get(language, TEXTS["en"])["reminder"].format(
                service=booking["service"], shop=shop["name"], time=_clock(booking["time"]))
            chat.send_buttons(booking["customer_phone"], text,
                              [(f"{action}:{booking['id']}", title) for action, title in BUTTONS])
            sent += 1
        except Exception:
            store.release_reminder(booking["id"])  # try again next minute
            log("reminder_failed", severity="ERROR", booking=booking["id"], error=traceback.format_exc())
    return sent


# --- delivery status: WhatsApp reports later whether a message we sent got through ---

def note_delivery(status: dict) -> None:
    """Meta's verdict on a message we sent. Sending only ever answers "accepted", so a refused
    reply shows up here and nowhere else; the dashboard shows it on that customer's chat."""
    # ponytail: one flag per chat, not per message, so a late "failed" for an older message can
    # overwrite a newer "delivered". Store Meta's message ID on each turn if that ever matters.
    phone = status.get("recipient_id", "")
    if status.get("status") == "failed":
        log("delivery_failed", severity="ERROR", status=status)
        store.set_delivery_error(phone, (status.get("errors") or [{}])[0].get("title", "Unknown error"))
    elif status.get("status") == "delivered":
        store.set_delivery_error(phone, "")


# --- the owner's own actions, from the dashboard ---

# What the customer is told when the owner changes their booking. The booking's line follows.
NOTICES = {
    "en": {"cancelled": "The shop has cancelled your booking:", "moved": "The shop has moved your booking to:"},
    "hi": {"cancelled": "दुकान ने आपकी बुकिंग रद्द कर दी है:", "moved": "दुकान ने आपकी बुकिंग का समय बदल दिया है:"},
    "mr": {"cancelled": "दुकानाने तुमची बुकिंग रद्द केली आहे:", "moved": "दुकानाने तुमच्या बुकिंगची वेळ बदलली आहे:"},
    "hinglish": {"cancelled": "Shop ne aapki booking cancel kar di hai:",
                 "moved": "Shop ne aapki booking ka time badal diya hai:"},
}
OWNER_STATUSES = ("confirmed", "cancelled", "completed", "no_show")


def owner_message(phone: str, text: str, role: str = "owner") -> None:
    """Sends a message the customer did not ask for and, once it is sent, adds it to the chat.

    Takes the customer's lock: a reply being prepared for them writes the whole message list
    back, and would otherwise drop this turn.
    """
    with _locks[phone]:
        chat.send_text(phone, text)
        conv = store.get_conversation(phone)
        store.save_conversation(phone, {"messages": conv["messages"] + [_turn(role, text)]})


def _notify(booking: dict, what: str) -> bool:
    """Tells the booking's customer what the owner did. False if nobody could be told."""
    phone = booking["customer_phone"]
    if not phone:
        return False  # the owner added it for a walk-in or a phone call: there is no chat
    try:
        notices = NOTICES.get(store.get_conversation(phone)["language"], NOTICES["en"])
        owner_message(phone, f"{notices[what]}\n{_line(booking)}", "assistant")
        return True
    except Exception:
        log("owner_notice_failed", severity="ERROR", booking=booking["id"], error=traceback.format_exc())
        return False


def _live(booking_id: str) -> dict:
    """The booking the owner picked, if it is still booked or confirmed."""
    booking = store.get_booking(booking_id) if booking_id.isalnum() else None
    if not booking or booking["status"] not in slots.ACTIVE:
        raise Rejected("That booking is no longer open, so nothing was changed.")
    return booking


# ponytail: only an open booking can be changed, so a wrong tap on Done or Cancel has no undo
# here. Add a "reopen" that runs the slot check if owners need it.
def owner_status(booking_id: str, status: str) -> dict:
    booking = _live(booking_id)
    if status not in OWNER_STATUSES:
        raise Rejected("Unknown status, so nothing was changed.")
    store.set_booking_status(booking_id, status)
    return {"told": status == "cancelled" and _notify(booking, "cancelled")}


def owner_move(booking_id: str, day: str, at: str) -> dict:
    """Moves a booking if the new time is free, then tells the customer."""
    booking = _live(booking_id)
    day, at = _when(day, at)
    moved = {**booking, **_save({**store.booking_times(day, at, booking["duration_min"]),
                                 "service": booking["service"]}, store.get_shop(), booking_id)}
    return {"told": _notify(moved, "moved")}


def owner_book(name: str, service: str, day: str, at: str) -> dict:
    """A booking the owner takes themselves, for a walk-in or a phone call. No chat, so no reminder."""
    shop = store.get_shop()
    chosen = _service(shop, service)
    day, at = _when(day, at)
    _save({**store.booking_times(day, at, chosen["duration_min"]), "shop_id": config.SHOP_ID,
           "customer_phone": "", "customer_name": name.strip()[:60] or "Walk-in",
           "service": chosen["name"], "created_at": store.now()}, shop)
    return {"told": False}


def owner_services(note: str) -> dict:
    """Adds or reprices services from the owner's own words. Answers {"saved": the lines now on the price list}."""
    found = gemini.price_list(note.strip()[:300]) if note.strip() else []
    if found is None:
        raise Rejected("Munshi could not read that just now. Please try again.")
    shop = store.get_shop()
    services = {s["name"].lower(): s for s in shop["services"]}
    saved = []
    for item in found:
        name, price, minutes = " ".join(str(item.get("name", "")).split())[:40], item.get("price"), item.get("duration_min")
        if not name or not isinstance(price, int) or not 0 < price <= 100_000:
            continue
        old = services.get(name.lower(), {})
        # No usable duration from the owner: keep the one the service has, or half an hour for a new one.
        if not isinstance(minutes, int) or minutes % slots.STEP or not slots.STEP <= minutes <= 240:
            minutes = old.get("duration_min", 30)
        services[name.lower()] = {"name": old.get("name", name), "price": price, "duration_min": minutes}
        saved.append(f"{old.get('name', name)} ₹{price}, {minutes} min")
    if not saved:
        raise Rejected('No service with a price was found. Try "beard trim 50 rs, 15 minutes".')
    if len(services) > 30:
        raise Rejected("The price list is full (30 services), so nothing was added.")
    store.save_shop({**shop, "services": list(services.values())})
    log("owner_services", saved=saved)
    return {"saved": saved}
