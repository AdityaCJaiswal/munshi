# Munshi

An AI employee for India's small local businesses. India has over 10 crore registered MSMEs
(Udyam and Udyam Assist registrations), more than 99% of them micro-enterprises. Munshi is for any
of them that takes appointments on chat: clinics, tuition classes, repair shops, salons.

Customers message the shop the way they already do, by text, voice note or photo, in Hindi,
Hinglish, English or Marathi. Munshi answers their questions, books, moves and cancels
appointments, sends a reminder with Confirm / Reschedule / Cancel buttons, and keeps the owner's
register up to date.

Nothing in the code is specific to a salon. The services, prices, hours and FAQs are the shop's own
data in Firestore, and the owner sets the price list by typing it in plain words. The demo shop
happens to be a salon.

Built on 5 December 2026 at GDG Pune's "Build with Gemini: Pune Metro Edition". Also entered in
YourStory's "Build with Google Gemini" on Hack2skill, under "Customer & Frontline Voice Agents".

- **Live demo:** [@Munshi25Bot](https://t.me/Munshi25Bot) on Telegram
- **Demo video and build journey:** https://www.linkedin.com/posts/adityajaiswal1_buildwithgemini-ugcPost-7535383443128545280-0q3S/
- **The five judging criteria, mapped to the code:** `AGENTS.md`

## Where it runs

Everything is deployed on Google Cloud. Nothing runs on a laptop, the dashboard included.

- **Cloud Run**: one service in `asia-south1` (Mumbai), one always-on instance. It serves the
  WhatsApp and Telegram webhooks, the reminder task and the owner's dashboard.
- **Gemini 3.8 Flash** through Vertex AI, which Google's documentation now presents as the Gemini
  Enterprise Agent Platform. Gemini 3.5 Flash-Lite is the fallback. The service signs in as itself;
  there is no API key.
- **Firestore** (Native mode, `asia-south1`): the shop profile, bookings, conversations, unanswered
  questions and processed message IDs.
- **Cloud Scheduler**: calls the reminder route every minute with a shared secret.

## What works today

- **Telegram, end to end.** Message [@Munshi25Bot](https://t.me/Munshi25Bot) by text or voice note
  to ask about services and prices, book, reschedule or cancel. Reminders arrive with Confirm,
  Reschedule and Cancel buttons. Tested live from a phone on 5–6 December 2026: text, Hindi and
  Hinglish voice notes, bookings, reminders, the Confirm button, owner messages and dashboard moves
  arriving on Telegram, and a newly added service quoted by the bot.
- **WhatsApp.** The WhatsApp Cloud API adapter shares the same code path: inbound messages are
  verified, processed and answered. Meta's business-account restriction (error 131031) currently
  blocks outbound delivery, and the dashboard shows the delivery status on each chat.
- **Dashboard.** `/dashboard?code=<access code>` shows a one-line summary with four live counts
  (booked today, confirmed, awaiting confirmation, chats that need the owner), the appointment
  register, every chat, and the questions Munshi could not answer. The owner can also act from it:
  - confirm a booking, mark it done or a no-show, cancel it, or move it to another free time
    (the customer is told on their chat app);
  - add a booking themselves, for a walk-in or a phone call;
  - write to a customer in their chat, and switch Munshi off for one chat to take over.
- **Price list in plain words.** On the dashboard the owner types a note such as
  `beard 50 rs, hair colour 800 rs 1 hour`. A second Gemini call (`gemini.price_list`, JSON schema)
  turns it into services with a price and a duration. The server validates and saves them
  (`flows.owner_services`), and Munshi can quote and book them at once. Tested on the live service
  on 6 December 2026: a service was added this way and the bot then quoted it.

## Try it

Open [@Munshi25Bot](https://t.me/Munshi25Bot) in Telegram, press Start, and send a voice note or a
text, for example:

- `Kal shaam 5 baje haircut book kar do.`
- `Facial kitne ka hai?`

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
Owner's price note ──► POST /api/services (access code) ──► Gemini returns services as JSON ──► validated, saved
```

Gemini only proposes. The server checks the service, the date and the slot, and saves the booking
itself. If the action is refused (the slot was just taken, say), Gemini's reply is thrown away and
it is asked again with the reason, so a customer is never told "booked" when nothing was saved.

A voice note goes to Gemini as audio: one call hears it, understands it and writes the reply.

## Where to start reading

`Dockerfile` starts `main:app`. To follow one message: `main.py` (`/telegram` or `/webhook`) →
`flows.handle` → `gemini.ask` → `flows._apply` (the server-side checks) → `store.py`. Reminders start
at `flows.send_reminders`, the price list at `flows.owner_services`. `python test_slots.py` checks the
slot maths with no network.

## Files

| File | What it holds |
| --- | --- |
| `main.py` | HTTP routes. Each checks who is calling, then hands over. |
| `flows.py` | What Munshi does: customer flow, button taps, owner, reminders. |
| `gemini.py` | Both prompts (the customer reply, the owner's price list), their schemas, retries and the fallback model. |
| `slots.py` | Pure slot maths: hours, capacity, 15-minute steps. Checked by `test_slots.py`. |
| `store.py` | Every Firestore read and write. |
| `whatsapp.py`, `telegram.py` | The two chat apps. `chat.py` picks one by the customer's ID. |
| `static/dashboard.html` | The owner's page: one file, no build step. |
| `seed.py`, `replay.py`, `samples/` | Demo shop profile; replays a signed webhook at a server. |

## Built with

Gemini 3.8 Flash (`google-genai`, through Vertex AI) · Cloud Run (one service) · Firestore · Cloud Scheduler ·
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

## Roadmap

- Spoken replies: answer a voice note with a voice note.
- Several shops on one deployment, with owner sign-up and sign-in in place of the dashboard access
  code.
- More than one instance: a queue per customer in place of today's in-process lock, which is why
  the service runs as exactly one instance.
- WhatsApp delivery as soon as Meta lifts the restriction on the business account.