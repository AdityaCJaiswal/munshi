# AGENTS.md

Repository guide for Munshi, a customer-facing AI employee for India's small appointment-based businesses. This guide covers the working prototype, its architecture, the five Build with Google Gemini evaluation criteria, and the code paths behind its capabilities.

- **Team:** Team Munshi — Aditya Jaiswal (solo entry)
- **Problem statement:** Customer & Frontline Voice Agents
- **Source:** https://github.com/AdityaCJaiswal/munshi
- **Live demo:** https://t.me/Munshi25Bot
- **Demo video and build journey:** https://www.linkedin.com/posts/adityajaiswal1_buildwithgemini-ugcPost-7535383443128545280-0q3S/
- **Presentation:** `munshi-final-deck.pdf` (final submission; slide references in this guide)

## What Munshi does

Munshi gives a small business an AI front-desk employee inside an existing chat app. A customer can send a natural voice note or text in Hindi, Hinglish, Marathi or English to ask about services, check availability, book, reschedule or cancel an appointment. Gemini understands the request and proposes an action; the server validates and executes it. Customers receive a text response and, for successful bookings, a receipt generated from saved booking data. The business owner manages the appointment register and customer conversations through a live dashboard.

**Gemini decides what to say and what action to propose. The server decides whether that action can be executed.**

Munshi runs on Google Cloud: Cloud Run (`asia-south1`), Firestore, Cloud Scheduler and Gemini through Vertex AI. Telegram and the WhatsApp Cloud API share the same application logic through `chat.py`.

## 1. Use case & business impact (20%)

### A practical frontline problem

In small salons, clinics, tuition classes and repair shops, the person providing the service is often also the receptionist. A barber cannot stop a haircut to answer a message, and a tutor cannot interrupt a lesson to schedule another customer. Unanswered enquiries can become lost business.

Munshi handles this operational workload directly:

- Answers service, price, opening-hours and availability questions from the shop's configured data.
- Converts customer enquiries into appointments without a separate booking app, form or menu.
- Accepts natural voice notes, reducing the effort of typing and accommodating customers who prefer speaking in their own language.
- Sends reminders with one-tap Confirm, Reschedule and Cancel actions, designed to reduce missed appointments.
- Gives owners visibility into customer conversations and the ability to intervene.
- Captures unanswered questions for the owner, helping identify gaps in the shop's service information.

The application is configurable across appointment-based businesses. Services, prices, durations, operating hours and FAQs come from the Firestore shop profile (`store.get_shop`). The owner can configure services in plain language (`flows.owner_services`, `gemini.price_list`), without editing prompts or source code.

### Market context and commercial model

The final deck cites over 10 crore Udyam/Udyam Assist MSME registrations (November 2026) and a 99.31% micro-enterprise share (IBEF, January 2026). These figures establish the broader small-business context for Munshi's appointment-based segment.

An illustrative salon with five missed enquiries per day and a ₹300 average transaction has a potential gross sales opportunity of ₹45,000 per month (5 × ₹300 × 30), assuming conversion of those enquiries.

The deck models a busy shop handling 15 chats and 10 bookings per day, with four Gemini calls per chat and approximately 3,200 tokens per call. Its indicative monthly cost is around ₹1,000 under a future shared-hosting model, including an estimated ₹500–1,000 for Gemini and approximately ₹50 for WhatsApp utility reminders. This provides a concrete basis for evaluating the commercial opportunity in a pilot.

### Business outcomes to measure

- After-hours bookings captured.
- Appointment no-show rate.
- Owner replies saved per day.

**Evidence:** Final deck slides 2–4 and 11–12; `store.get_shop`, `flows._context`, `flows._apply`, `flows.send_reminders`, `store.add_unanswered`.

## 2. Gemini Enterprise capability (25%)

### Gemini is the decision-making component

The Gemini integration uses Gemini 3.8 Flash on Vertex AI through the Google Gen AI SDK, with Gemini 3.5 Flash-Lite as the fallback. Cloud Run authenticates using its Google Cloud service account (`genai.Client(vertexai=True, ...)`), rather than an embedded Gemini API key. The architecture and technology choices are documented in final deck slides 8–10.

The core customer workflow depends on Gemini for:

- **Native multimodal understanding:** `gemini.ask` submits text and audio or image input directly to the Interactions API. A voice note reaches Gemini as audio, without a separate speech-to-text service.
- **Contextual reasoning:** `flows._context` supplies the shop profile, current time in IST, available slots for seven days, existing customer bookings, conversation summary and the last ten messages.
- **Structured decisions:** `gemini.Reply` defines the response schema, including reply, language, transcript, action, service, date, time, booking ID, unanswered question and summary.
- **Agentic execution:** Gemini chooses `none`, `book`, `reschedule`, `cancel` or `handover`. `flows._apply` validates and executes the selected action. The model is responsible for interpreting customer intent; business rules and persisted state remain under server control.
- **Feedback-driven correction:** When an action is rejected, the server discards the initial response, returns the reason and available alternatives to Gemini, and requests a revised answer.
- **Resilient model access:** The implementation includes a retry on 429/500/503, a 12-second timeout, fallback to Gemini 3.5 Flash-Lite and a holding response with owner attention when model access fails.

Gemini also powers a second workflow: converting the owner's plain-language price list into structured services through `gemini.price_list`. For example, `beard 50 rs, hair colour 800 rs 1 hour` becomes structured shop configuration that can be used in subsequent customer conversations and booking requests.

### Concrete voice-to-action example

Final deck slide 10 includes a structured response from a voice note sent on 5 December 2026. Selected fields from that example:

```json
{
  "language": "hinglish",
  "action": "book",
  "service": "Haircut",
  "date": "2026-12-06",
  "time": "17:00"
}
```

The complete response schema also carries the customer-facing reply, transcript and summary. The action is handed to the server for validation and persistence. Final deck slide 6 separately shows a live Telegram voice-note booking and its server-generated receipt.

### Why the agent architecture matters

Munshi combines the flexibility of language-model reasoning with deterministic application logic. Gemini handles ambiguous natural-language requests and conversational context; the server handles availability, ownership of bookings and transactional updates. Reminder button taps use deterministic server logic, avoiding an unnecessary model call.

**Evidence:** `gemini.py` (`Reply`, `ask`, `price_list`), `flows.py` (`_context`, `_customer`, `_apply`, `_service`, `_when`, `_pick`, `_save`), `slots.py`, `store._save`; final deck slides 5, 8–10.

## 3. Product quality & execution (25%)

### Working cloud deployment

The application is deployed as one FastAPI/Python container on Cloud Run in Mumbai, with Firestore as persistent storage and Cloud Scheduler for reminder automation. The same service hosts messaging webhooks, the owner dashboard and background-task endpoints.

On 5–6 December 2026, live phone tests covered Telegram text and Hindi/Hinglish voice notes, bookings, reminders, confirmation buttons, owner messages, dashboard rescheduling and a newly configured service subsequently quoted by the bot.

Final deck slide 6 shows a real Telegram voice-note booking; slide 7 shows the deployed owner dashboard with appointment records, customer chats, booking controls and service configuration. The dashboard refreshes every three seconds.

The working end-to-end channel is Telegram. The WhatsApp adapter also processes inbound messages and generates responses; Meta's business-account restriction (error 131031) currently blocks outbound delivery, with the delivery status surfaced in the dashboard.

### Reliable application logic

| Engineering capability | Implementation |
| --- | --- |
| Availability and concurrency | `slots.py`, `store._save`: recheck availability within a Firestore transaction before persisting a booking |
| Duplicate webhook handling | `store.claim_message`, `flows.handle`: claim incoming message IDs and use per-customer locking |
| Reminder coordination | `store.claim_reminder`, `flows.send_reminders`: transaction-based reminder claiming |
| State-grounded receipts | `flows._line`: construct the receipt from saved booking data |
| Rejected actions | `flows._customer`: discard the initial response and request a revised answer after rejection |
| Human handover | `flows._apply`, dashboard pause and owner messaging controls |
| Webhook verification | Meta signature and Telegram secret-header verification; see `whatsapp.py` and `main.py` |
| Protected endpoints | Shared task secret and dashboard access code, constant-time checks and rejection paths |
| Browser data minimization | `main._masked`, `main._public_id`: masked identifiers instead of full phone numbers or chat IDs |
| Configuration | `config.py`, `.gitignore`: environment-based secret configuration |
| Model recovery | `gemini.ask`: retry, fallback and escalation paths |

### Complete customer and owner workflows

Customers can ask questions, book, reschedule, cancel and respond to reminders. Owners can confirm, mark done or no-show, move or cancel bookings, add walk-ins, message customers, pause automation for a chat and configure the service catalog. Unanswered questions are saved for follow-up.

The prototype is deliberately compact: approximately 2,000 lines across twelve Python files and a single HTML dashboard, with no frontend build step. The slot-mathematics test passes (`python test_slots.py`). The current deployment serves one configured shop, with the shop profile supplying business-specific behavior.

**Evidence:** `main.py`, `flows.py`, `store.py`, `slots.py`, `static/dashboard.html`, `test_slots.py`, `Dockerfile`; final deck slides 4–9 and 13.

## 4. Innovation & presentation (20%)

Munshi's differentiation is the combination of natural multilingual voice interaction, transaction-backed appointment execution and owner-configurable business workflows within existing messaging channels.

| Design choice | Customer or business value |
| --- | --- |
| Native voice-note understanding | Speak naturally rather than navigate menus or fill out forms |
| One multimodal reasoning call | Interpret the audio, reason over business context and propose a structured action without a separate transcription pipeline |
| Server-owned availability and booking state | Business rules determine whether a proposed booking can be saved |
| Persisted-data receipts | The booking details in the receipt come from the appointment register |
| Plain-language shop setup | Owners configure services through familiar language rather than code |
| Human takeover and unanswered-question tracking | Owners can intervene and improve their business knowledge over time |
| Shared chat adapter | Customer workflows remain consistent across messaging integrations |

### Pune Metro relevance

Booking receipts include the shop's configured nearest metro station and walking time. The deck shows the example `Civil Court metro, 6 min walk`, generated from the shop profile. This connects appointment discovery to local accessibility without requiring Gemini to invent location information.

### Presentation and demo

The final deck follows the customer experience from voice input to booking receipt and owner dashboard. It includes a process diagram (slide 5), screenshots from the deployed prototype (slides 6–7), cloud architecture (slide 8), the Gemini response example (slide 10), business economics (slide 11) and a QR code for the live demo (slide 13). The LinkedIn demo video complements the deck by showing the customer chat and owner dashboard side by side.

**Evidence:** `gemini.ask`, `gemini.price_list`, `flows._line`, `flows._apply`, `store.add_unanswered`; final deck slides 3–10, 12–13.

## 5. User generated content (10%)

The public #BuildwithGemini LinkedIn post documents the build journey, links the code and live bot, and includes the demonstration video:

https://www.linkedin.com/posts/adityajaiswal1_buildwithgemini-ugcPost-7535383443128545280-0q3S/

It gives the community access to the idea, the engineering approach and the working experience beyond the submitted repository. Engagement can be viewed on the linked post.

## Repository walkthrough

Follow a customer message through the system:

1. `Dockerfile` starts `uvicorn main:app`.
2. `main.py`: `POST /telegram` or `POST /webhook` verifies the caller, acknowledges the request and schedules `flows.handle(msg)`.
3. `flows.handle`: claims the message ID, takes a per-customer lock and routes to `_button`, `_owner` or `_customer`.
4. `flows._customer`: loads shop data, computed availability, customer bookings and history with `_context`; downloads media through `chat.download` when present.
5. `gemini.ask`: submits the multimodal request with a schema-enforced `Reply` and model fallback.
6. `flows._apply`: validates the proposed action; `flows._save` and `store._save` perform the transactional booking update. The `Rejected` branch requests a revised model response when necessary.
7. `flows._line` constructs a receipt from saved booking data, `chat.py` delivers the response and `store.save_conversation` persists the conversation.

Other entry points:

| Workflow | Entry point |
| --- | --- |
| Reminder scheduling | `POST /tasks/send-reminders`, `flows.send_reminders`; Cloud Scheduler every minute, ten-minute reminder window |
| Confirm, Reschedule, Cancel buttons | `flows._button`; deterministic button-ID handling |
| Owner dashboard and state | `GET /dashboard`, `GET /api/state`, `static/dashboard.html` |
| Owner booking, messaging and pause controls | `POST /api/booking`, `/api/message`, `/api/pause`; `flows.owner_*` |
| Natural-language service setup | `POST /api/services`, `flows.owner_services`, `gemini.price_list` |
| WhatsApp delivery status | `flows.note_delivery` |

## Try the prototype

Open [@Munshi25Bot](https://t.me/Munshi25Bot) in Telegram and press Start. Example interactions:

- Ask by voice or text: `Kal shaam 5 baje haircut book kar do.`
- Ask about a price: `Facial kitne ka hai?`
- Request an appointment change or cancellation.
- For a booking within the reminder window, use the Confirm, Reschedule or Cancel button when the reminder arrives.

The owner dashboard shows booking and conversation state. Deployment configuration and environment requirements are documented in `README.md`.

## Verification and local checks

| Scenario | Expected behavior | Code path |
| --- | --- | --- |
| Voice-note appointment request | Native audio input produces a structured proposal; valid booking produces a persisted-data receipt | `gemini.ask`, `flows._customer`, `flows._line` |
| Conflicting booking requests | Transactional availability check prevents overlap | `store._save`, `slots.py` |
| Unavailable requested slot | Rejected action triggers a revised response | `flows._customer`, `flows._save` |
| Duplicate webhook | Message ID claim prevents repeat processing | `store.claim_message` |
| Reminder confirmation | Button ID updates state directly | `flows._button` |
| New service in plain language | Gemini parses the service and the server saves it for subsequent queries | `gemini.price_list`, `flows.owner_services` |
| Primary model failure | Retry and fallback path handles the failure | `gemini.ask` |

Use an isolated test shop/database for concurrency or failure-injection checks.

```sh
python test_slots.py
pip install -r requirements.txt && python telegram.py
```

The first command checks slot mathematics without cloud dependencies. The second runs the Telegram parsing self-check after installing dependencies. Running the full server requires the Google Cloud configuration and environment variables in `README.md`.

## Contributor conventions

- Keep secrets in environment variables, not source code.
- Validate model-proposed actions in application code before persistence.
- Generate booking receipts from saved records.
- Keep full phone numbers and chat IDs out of browser responses.
- Keep `python test_slots.py` passing when modifying booking logic.

