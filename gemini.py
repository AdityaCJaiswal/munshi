"""The one place that calls Gemini: the prompt, the reply schema, retries and the fallback model."""
import json
import base64
import time
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel

import config
from config import log

SYSTEM_PROMPT = """\
You are Munshi, the chat assistant of a small Indian shop. You talk to the shop's customers, \
who write to the shop on WhatsApp or Telegram.

Each request gives you: the current date and time in India, the shop profile, the free start \
times for the next 7 days, this customer's upcoming bookings, a summary and the last messages of \
the conversation, and the customer's new message. The new message is text, a voice note or a photo.

Answer with JSON only, matching the schema.

HOW TO TALK
- Reply in the customer's language and script: Marathi (mr), Hindi (hi), English (en) or \
Hinglish (hinglish). If they write Marathi or Hindi in Latin letters, answer the same way.
- Sound like a helpful shop employee in a chat: short and warm, one or two sentences, no markdown.
- Ask for one missing detail at a time: the service, then the day, then the time, then the name.

FACTS
- Take services, prices, timings, the address and policies only from the shop profile. Never invent them.
- If the profile does not answer the customer's question, say the owner will confirm, and put \
the question in unanswered_question.
- If the customer wants a service the shop does not offer, say so politely, mention what the \
shop does offer, and put the request in unanswered_question.
- For a photo, say which of the shop's services matches it and its price.
- Offer only times listed under FREE START TIMES. A range such as 10:00-13:30 means any start \
from 10:00 to 13:30 in 15-minute steps. "kal", "udya" and "tomorrow" are relative to NOW.
- If the time the customer wants is not free, offer the nearest free times.

ACTIONS
- book: only when you know the service, the date, the time and the customer's name, and the \
time is free. Fill service (the exact name from the profile), date (YYYY-MM-DD), time (HH:MM, \
24-hour) and name. In reply, tell the customer it is booked.
- reschedule: the customer wants to move an existing booking and has given a new free day and \
time. Fill booking_id from their upcoming bookings, plus date and time.
- If the customer already has an upcoming booking and asks for an appointment without saying \
whether to move it (no "move", "change" or "reschedule" in any language), do not guess: ask \
whether to move the existing booking or book another one, and return action none. Do not ask if \
the last messages already make it clear, for example they tapped Reschedule or have just answered \
that question.
- cancel: the customer wants to cancel a booking. Fill booking_id.
- handover: the customer asks for the owner or a person, or is clearly upset. In reply, say \
the owner will get in touch.
- none: everything else, including while you are still collecting details.
- The server performs the action after you answer. Never say something is booked, moved or \
cancelled unless you return that action in the same answer.
- A SERVER NOTE in the request overrides what the customer asked: follow it and return action none.

OTHER FIELDS
- user_text: what the customer said, in their own words. Transcribe a voice note. Describe a \
photo in a few words.
- summary: one line in English about the conversation so far, written for the shop owner.
- Fields that do not apply must be empty strings.
"""


class Reply(BaseModel):
    """What Gemini must return. Flat on purpose: every field is a required plain string,
    because not every JSON Schema feature is supported. Unused fields come back empty."""

    reply: str
    language: Literal["mr", "hi", "en", "hinglish"]
    user_text: str
    action: Literal["none", "book", "reschedule", "cancel", "handover"]
    booking_id: str
    name: str
    service: str
    date: str
    time: str
    unanswered_question: str
    summary: str


# Gemini through Google Cloud (Vertex AI), so there is no API key to keep secret: the app signs in
# as the Cloud Run service account (on a laptop, as your gcloud login) and the project is billed.
_client = genai.Client(
    vertexai=True,
    project=config.GOOGLE_CLOUD_PROJECT,
    location="global",  # the worldwide shared pool, which Google recommends for the fewest "busy" errors
    http_options=types.HttpOptions(
        # Milliseconds. Answers normally take 2-5 s; a slow one is cut off so the fallback model can answer.
        timeout=12_000,
        # attempts counts the first try, so this is one retry.
        retry_options=types.HttpRetryOptions(attempts=2, initial_delay=1.0, http_status_codes=[429, 500, 503]),
    ),
)


def ask(context: str, text: str, media: bytes | None = None, mime_type: str = "") -> Reply | None:
    """Sends the context and the customer's message (text, voice note or photo) to Gemini.

    A voice note goes in as audio: one call hears it, understands it and writes the reply.
    The SDK retries API errors; after that the fallback model gets the same request.
    Returns None if both models fail, so the caller can send the holding message.
    """
    parts = [{"type": "text", "text": f"{context}\n\nNEW MESSAGE FROM THE CUSTOMER:\n{text or '(attached)'}"}]
    if media:
        kind = "audio" if mime_type.startswith("audio/") else "image"
        parts.append({"type": kind, "data": base64.b64encode(media).decode(), "mime_type": mime_type})

    for model in (config.GEMINI_MODEL, config.GEMINI_FALLBACK_MODEL):
        started = time.monotonic()
        try:
            interaction = _client.interactions.create(
                model=model,
                system_instruction=SYSTEM_PROMPT,
                input=parts,
                response_format={"type": "text", "mime_type": "application/json", "schema": Reply.model_json_schema()},
                generation_config={"thinking_level": "low"},
                store=False,  # the conversation history lives in Firestore, not on Google's side
            )
            raw = interaction.output_text
            log("gemini", model=model, seconds=round(time.monotonic() - started, 2),
                request=parts[0]["text"], media=mime_type, response=raw)
            return Reply.model_validate_json(raw)
        # Broad on purpose: an API error, a timeout and a reply that fails the schema all mean
        # "try the next model". ponytail: a bad reply is not retried on the same model;
        # schema-enforced output makes that rare.
        except Exception as error:
            log("gemini_failed", severity="ERROR", model=model,
                seconds=round(time.monotonic() - started, 2), error=repr(error))
    return None


PRICE_LIST_PROMPT = """\
You turn a shop owner's note into the shop's price list. The note may be in English, Hindi,
Marathi or Hinglish, for example "beard 50 rs, haircut 100 rs, facial 500 45 min".
For every service the note names with a price, return:
- name: short, as a customer would say it, first letter capital (for example "Beard trim").
- price: whole rupees.
- duration_min: the minutes the owner gives for it, or 0 if they give none.
Never invent a service or a price. If the note names no service with a price, return an empty list.
"""
# Written by hand, not from a pydantic model: a nested model's schema uses $ref, a flat dict does not.
_PRICE_LIST_SCHEMA = {
    "type": "object",
    "properties": {"services": {"type": "array", "items": {
        "type": "object",
        "properties": {"name": {"type": "string"}, "price": {"type": "integer"}, "duration_min": {"type": "integer"}},
        "required": ["name", "price", "duration_min"],
    }}},
    "required": ["services"],
}


def price_list(note: str) -> list[dict] | None:
    """Turns the owner's own words into services: [{"name", "price", "duration_min"}]. None if both models fail."""
    for model in (config.GEMINI_MODEL, config.GEMINI_FALLBACK_MODEL):
        try:
            interaction = _client.interactions.create(
                model=model,
                system_instruction=PRICE_LIST_PROMPT,
                input=[{"type": "text", "text": note}],
                response_format={"type": "text", "mime_type": "application/json", "schema": _PRICE_LIST_SCHEMA},
                generation_config={"thinking_level": "low"},
                store=False,
            )
            log("gemini_price_list", model=model, request=note, response=interaction.output_text)
            return json.loads(interaction.output_text)["services"]
        except Exception as error:  # same rule as ask(): any failure means "try the next model"
            log("gemini_failed", severity="ERROR", model=model, error=repr(error))
    return None
