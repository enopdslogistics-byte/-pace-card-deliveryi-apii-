"""Outgoing webhooks: Pace notifies the bank's server whenever a delivery changes."""
import json
import logging
import time

import httpx

from .config import settings
from .security import sign_payload

log = logging.getLogger("pace.webhooks")


def send_webhook(url: str, secret: str, payload: dict) -> int | None:
    """POST the payload, signed with HMAC-SHA256. Retries with backoff. Returns final HTTP status."""
    body = json.dumps(payload, separators=(",", ":"), default=str).encode()
    headers = {
        "Content-Type": "application/json",
        "X-Pace-Event": payload.get("event", ""),
        "X-Pace-Signature": "sha256=" + sign_payload(secret, body),
    }
    last_status = None
    for attempt in range(1, settings.webhook_retries + 1):
        try:
            resp = httpx.post(url, content=body, headers=headers, timeout=settings.webhook_timeout_seconds)
            last_status = resp.status_code
            if 200 <= resp.status_code < 300:
                return last_status
            log.warning("Webhook %s returned %s (attempt %s)", url, resp.status_code, attempt)
        except httpx.HTTPError as exc:
            log.warning("Webhook %s failed: %s (attempt %s)", url, exc, attempt)
        if attempt < settings.webhook_retries:
            time.sleep(2 ** attempt)
    log.error("Webhook to %s gave up after %s attempts", url, settings.webhook_retries)
    return last_status
