"""Every Firestore read and write. Nothing else in the app touches the database.

Queries filter on one field only, so no composite index ever has to be built.
"""
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from google.api_core.exceptions import AlreadyExists, NotFound
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import config
import slots

IST = ZoneInfo("Asia/Kolkata")
db = firestore.Client()
_shop_cache = {"at": 0.0, "shop": None}


class SlotTaken(Exception):
    """The requested start time is no longer free."""


def now() -> datetime:
    """The current time in India. The only clock the app reads."""
    return datetime.now(IST)


def _rows(docs) -> list[dict]:
    return [{"id": doc.id, **doc.to_dict()} for doc in docs]


# --- webhook dedupe ---

def claim_message(message_id: str) -> bool:
    """True the first time a message ID is seen, False when the chat app delivers it again."""
    try:
        # WhatsApp IDs are base64 and can contain "/", which Firestore does not allow in an ID.
        db.collection("processed_messages").document(message_id.replace("/", "_")).create(
            {"at": firestore.SERVER_TIMESTAMP})
        return True
    except AlreadyExists:
        return False


# --- shop ---

def get_shop() -> dict:
    """The shop profile, cached for a minute because every message needs it."""
    if not _shop_cache["shop"] or time.monotonic() - _shop_cache["at"] > 60:
        shop = db.collection("shops").document(config.SHOP_ID).get().to_dict()
        if not shop:
            raise RuntimeError(f"Shop '{config.SHOP_ID}' is not in Firestore. Run seed.py first.")
        _shop_cache.update(at=time.monotonic(), shop=shop)
    return _shop_cache["shop"]


def save_shop(shop: dict) -> None:
    db.collection("shops").document(config.SHOP_ID).set(shop)
    _shop_cache["shop"] = None


# --- bookings ---

def booking_times(day: str, at: str, duration_min: int) -> dict:
    """The time fields of a new or moved booking. `date` and `time` are Indian wall-clock."""
    start = datetime.fromisoformat(f"{day}T{at}").replace(tzinfo=IST)
    return {"date": day, "time": at, "start": start, "duration_min": duration_min,
            "status": "booked", "reminder_sent": False}


def bookings_on(days: list[str]) -> list[dict]:
    """All bookings on the given Indian dates (at most 30), whatever their status."""
    return _rows(db.collection("bookings").where(filter=FieldFilter("date", "in", days)).stream())


def customer_bookings(customer: str) -> list[dict]:
    """This customer's active bookings that have not started yet, soonest first."""
    rows = _rows(db.collection("bookings").where(filter=FieldFilter("customer_phone", "==", customer)).stream())
    upcoming = [b for b in rows if b["status"] in slots.ACTIVE and b["start"] > now()]
    return sorted(upcoming, key=lambda b: b["start"])


def get_booking(booking_id: str) -> dict | None:
    snapshot = db.collection("bookings").document(booking_id).get()
    return {"id": snapshot.id, **snapshot.to_dict()} if snapshot.exists else None


def set_booking_status(booking_id: str, status: str) -> None:
    db.collection("bookings").document(booking_id).update({"status": status})


@firestore.transactional
def _save(transaction, ref, fields: dict, shop: dict) -> None:
    day_ref = db.collection("days").document(f"{config.SHOP_ID}_{fields['date']}")
    day_ref.get(transaction=transaction)
    same_day = db.collection("bookings").where(filter=FieldFilter("date", "==", fields["date"]))
    others = [b for b in _rows(same_day.stream(transaction=transaction)) if b["id"] != ref.id]
    if not slots.is_free(shop, others, fields["duration_min"], fields["date"], fields["time"], now()):
        raise SlotTaken(f"{fields['date']} {fields['time']}")
    # Every booking on a day also updates that day's shared document, so two simultaneous
    # bookings always collide: Firestore reruns one of them, and it sees the other's booking.
    transaction.set(day_ref, {"version": firestore.Increment(1)}, merge=True)
    transaction.set(ref, fields, merge=True)


def save_booking(fields: dict, booking_id: str | None = None) -> str:
    """Creates a booking, or moves the one named by booking_id, if the slot is still free.

    Returns the booking ID. Raises SlotTaken otherwise.
    """
    bookings = db.collection("bookings")
    ref = bookings.document(booking_id) if booking_id else bookings.document()
    _save(db.transaction(), ref, fields, get_shop())
    return ref.id


# --- reminders ---

def due_reminders(lead_minutes: int) -> list[dict]:
    """Active bookings that start within the lead time and have not been reminded.

    A booking the owner added for a walk-in has no customer to message, so it is left out.
    """
    start = now()
    query = (db.collection("bookings")
             .where(filter=FieldFilter("start", ">=", start))
             .where(filter=FieldFilter("start", "<=", start + timedelta(minutes=lead_minutes))))
    return [b for b in _rows(query.stream())
            if not b["reminder_sent"] and b["status"] in slots.ACTIVE and b["customer_phone"]]


@firestore.transactional
def _claim(transaction, ref) -> bool:
    snapshot = ref.get(transaction=transaction)
    if not snapshot.exists or snapshot.get("reminder_sent"):
        return False
    transaction.update(ref, {"reminder_sent": True})
    return True


def claim_reminder(booking_id: str) -> bool:
    """True for exactly one caller, so overlapping scheduler runs cannot both send."""
    return _claim(db.transaction(), db.collection("bookings").document(booking_id))


def release_reminder(booking_id: str) -> None:
    """Puts a claimed reminder back when sending it failed, so the next run retries."""
    db.collection("bookings").document(booking_id).update({"reminder_sent": False})


# --- conversations ---

def get_conversation(customer: str) -> dict:
    saved = db.collection("conversations").document(customer).get().to_dict() or {}
    return {"name": "", "messages": [], "summary": "", "language": "en",
            "ai_paused": False, "call_requested": False, **saved}


def save_conversation(customer: str, changes: dict) -> None:
    """Merges the changed fields, so a pause set from the dashboard meanwhile is not overwritten."""
    if "messages" in changes:
        changes["messages"] = changes["messages"][-10:]
    db.collection("conversations").document(customer).set(changes, merge=True)


def all_conversations() -> list[dict]:
    return _rows(db.collection("conversations").stream())


def set_paused(customer: str, paused: bool) -> None:
    """Pausing stops AI replies. Resuming also clears the call request, since the owner has stepped in."""
    changes = {"ai_paused": paused} if paused else {"ai_paused": False, "call_requested": False}
    db.collection("conversations").document(customer).update(changes)


def set_delivery_error(customer: str, error: str) -> None:
    """Why WhatsApp refused the last message to this customer; "" once a message gets through."""
    try:
        db.collection("conversations").document(customer).update({"delivery_error": error})
    except NotFound:
        pass  # a message to someone with no chat here, such as the owner's alert


# --- questions for the owner ---

def add_unanswered(question: str, customer: str) -> None:
    db.collection("unanswered").add({"question": question, "customer_phone": customer, "ts": firestore.SERVER_TIMESTAMP})


def unanswered(limit: int = 10) -> list[dict]:
    """The newest questions Munshi had no answer for."""
    newest = db.collection("unanswered").order_by("ts", direction=firestore.Query.DESCENDING).limit(limit)
    return _rows(newest.stream())
