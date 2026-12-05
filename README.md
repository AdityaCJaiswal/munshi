# Munshi

An AI employee for small Indian shops. Customers message the shop the way they already do, by
text, voice note or photo, in Marathi, Hindi, English or Hinglish. Munshi answers their questions,
books, moves and cancels appointments, sends a reminder with Confirm / Reschedule / Cancel
buttons, and keeps the owner's register up to date.

Built on 5 December 2026 at GDG Pune's "Build with Gemini: Pune Metro Edition".

## What works today

- **Telegram, both ways.** Message [@Munshi25Bot](https://t.me/Munshi25Bot): text, voice notes,
  bookings, reminders and button taps all work end to end.
- **WhatsApp, inbound (tested from the owner's phone so far).** A message sent to the shop's
  WhatsApp test number reaches Munshi and is answered, but Meta has locked the new business
  account (error 131031), so the reply is not delivered to the customer's phone. The dashboard
  shows this on the chat as "Reply not delivered", with Meta's reason. The WhatsApp code path is
  the same one Telegram uses.
- **Dashboard.** `/dashboard?code=<access code>` shows the appointment register, every chat, and
  the questions Munshi could not answer. The owner can also act from it:
  - confirm a booking, mark it done or a no-show, cancel it, or move it to another free time
    (the customer is told on their chat app);
  - add a booking themselves, for a walk-in or a phone call;
  - write to a customer in their chat, and switch Munshi off for one chat to take over.

## How a message is handled

```
WhatsApp ──► POST /webhook  (signature checked) ─┐
Telegram ──► POST /telegram (secret header)      ├─► answer 200, then in the background:
                                                 │
   1. drop duplicates          (Firestore: processed_messages)
   2. build the context        (shop profile, free times for 7 days, this customer's bookings, last 10 messages)
   3. one Gemini call          (text, audio or image in; JSON out: reply + action)
   4. the server does the action (book / reschedule / cancel / hand over) inside a Firestore transaction
   5. send the reply, with a receipt line built from what was actually saved

Cloud Scheduler ──► POST /tasks/send-reminders (every minute, shared secret) ──► reminder with 3 buttons
Button tap ──► handled in code by button ID, never by Gemini
```

Gemini only proposes. The server checks the service, the date and the slot, and saves the booking
itself. If the action is refused (the slot was just taken, say), Gemini's reply is thrown away and
it is asked again with the reason, so a customer is never told "booked" when nothing was saved.

A voice note goes to Gemini as audio: one call hears it, understands it and writes the reply.

## Files

| File | What it holds |
| --- | --- |
| `main.py` | HTTP routes. Each checks who is calling, then hands over. |
| `flows.py` | What Munshi does: customer flow, button taps, owner, reminders. |
| `gemini.py` | The prompt, the reply schema, retries and the fallback model. |
| `slots.py` | Pure slot maths: hours, capacity, 15-minute steps. Checked by `test_slots.py`. |
| `store.py` | Every Firestore read and write. |
| `whatsapp.py`, `telegram.py` | The two chat apps. `chat.py` picks one by the customer's ID. |
| `static/dashboard.html` | The owner's page: one file, no build step. |
| `seed.py`, `replay.py`, `samples/` | Demo shop profile; replays a signed webhook at a server. |

## Built with

Gemini (`google-genai`, through Vertex AI) · Cloud Run (one service) · Firestore · Cloud Scheduler ·
FastAPI · WhatsApp Cloud API · Telegram Bot API.

## Run it

Settings come from environment variables; nothing secret is in this repository.

| Variable | Meaning |
| --- | --- |
| `WHATSAPP_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `GRAPH_API_VERSION` | WhatsApp Cloud API |
| `TELEGRAM_BOT_TOKEN` | Optional. Blank switches Telegram off. |
| `GOOGLE_CLOUD_PROJECT`, `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL` | Gemini through Vertex AI |
| `SHOP_ID` | Which shop profile in Firestore to serve |
| `TASKS_SECRET` | Shared secret for the `/tasks/*` routes |
| `DASHBOARD_CODE` | Access code for the dashboard |
| `OWNER_PHONE`, `REMINDER_LEAD_MINUTES` | Optional: owner alerts; minutes before a booking to remind (10) |

```sh
pip install -r requirements.txt
python test_slots.py && python telegram.py   # self-checks, no network
python seed.py                               # writes the demo shop to Firestore
uvicorn main:app --port 8080
python replay.py samples/text.json 9198XXXXXXXX   # a signed WhatsApp message, as Meta would send it
```

Deploy with `gcloud run deploy munshi --source .` and exactly one instance
(`--min-instances=1 --max-instances=1 --no-cpu-throttling`), then call `POST /tasks/telegram-webhook`
once with the `X-Tasks-Secret` header to point the bot at the service.

## Known limits

- One instance only: messages from one customer are kept in order by an in-process lock.
- One shop per deployment (`SHOP_ID`).
- The dashboard polls every 3 seconds, and its access code travels in the URL. Everyone who has
  the link gets the owner's controls too; there is no separate read-only view.
- WhatsApp only allows a free-text message within 24 hours of the customer's last one, so the
  owner's own messages and notices can fail there. Telegram has no such limit.
- A booking closed from the dashboard (done, no-show, cancelled) cannot be reopened there.
- Replies are text only. Photos are understood but not yet tested on a phone.