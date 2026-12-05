"""Posts a saved WhatsApp webhook payload to a running server, signed the way Meta signs it.

Usage: python replay.py samples/text.json 9198XXXXXXXX [url]

In the sample file, REPLAY_ID becomes a fresh message ID, REPLAY_FROM the phone number,
and REPLAY_BUTTON the value of the REPLAY_BUTTON environment variable (e.g. confirm:abc123).
The signature check on the server stays on; this script signs with the real app secret.
"""
import hashlib
import hmac
import os
import sys
import time

import httpx

path, phone = sys.argv[1], sys.argv[2]
url = sys.argv[3] if len(sys.argv) > 3 else "http://localhost:8080/webhook"
with open(path, "rb") as sample:
    body = (sample.read()
            .replace(b"REPLAY_ID", f"wamid.replay{time.time_ns()}".encode())
            .replace(b"REPLAY_FROM", phone.encode())
            .replace(b"REPLAY_BUTTON", os.environ.get("REPLAY_BUTTON", "").encode()))
signature = "sha256=" + hmac.new(os.environ["WHATSAPP_APP_SECRET"].encode(), body, hashlib.sha256).hexdigest()
response = httpx.post(url, content=body, headers={"X-Hub-Signature-256": signature, "Content-Type": "application/json"})
print(response.status_code, response.text)
