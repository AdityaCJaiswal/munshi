"""Settings from environment variables, read once at startup, plus the log helper.

A missing required variable stops the app from starting, so a bad deploy never
goes live: Cloud Run keeps serving the previous revision.
"""
import json
import os


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


WHATSAPP_TOKEN = _required("WHATSAPP_TOKEN")
WHATSAPP_APP_SECRET = _required("WHATSAPP_APP_SECRET")
WHATSAPP_PHONE_NUMBER_ID = _required("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_VERIFY_TOKEN = _required("WHATSAPP_VERIFY_TOKEN")
GRAPH_API_VERSION = _required("GRAPH_API_VERSION")
GOOGLE_CLOUD_PROJECT = _required("GOOGLE_CLOUD_PROJECT")  # Gemini is called, and billed, through this project
GEMINI_MODEL = _required("GEMINI_MODEL")
GEMINI_FALLBACK_MODEL = _required("GEMINI_FALLBACK_MODEL")
SHOP_ID = _required("SHOP_ID")
TASKS_SECRET = _required("TASKS_SECRET")
DASHBOARD_CODE = _required("DASHBOARD_CODE")

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()  # blank switches Telegram off
OWNER_PHONE = os.environ.get("OWNER_PHONE", "").strip()  # blank switches owner features off
REMINDER_LEAD_MINUTES = int(os.environ.get("REMINDER_LEAD_MINUTES", "10"))


def log(event: str, severity: str = "INFO", **fields) -> None:
    """One JSON line per event; Cloud Logging turns the keys into searchable fields."""
    line = {"severity": severity, "message": event, **fields}
    print(json.dumps(line, default=str, ensure_ascii=False), flush=True)
