"""SMS sending through Termii (https://termii.com).

Set these in the environment to switch SMS on:
  TERMII_API_KEY     your Termii API key (Termii dashboard)
  TERMII_SENDER_ID   your approved sender ID, 3-11 characters
  TERMII_BASE_URL    the base URL shown on your Termii dashboard
  TERMII_CHANNEL     "dnd" (default, recommended for delivery codes) or "generic"
Without TERMII_API_KEY and TERMII_SENDER_ID, messages are not sent (only logged).
"""
import logging

import httpx

from .config import settings

log = logging.getLogger("pace.sms")


def mask_phone(phone: str) -> str:
    return phone[:4] + "*" * max(len(phone) - 8, 0) + phone[-4:]


def sms_enabled() -> bool:
    return bool(settings.termii_api_key and settings.termii_sender_id)


def send_sms(phone: str, message: str) -> bool:
    """Send one SMS. Returns True if the provider accepted it. Never raises."""
    if not sms_enabled():
        if settings.is_production:
            log.warning("SMS not configured; message to %s NOT sent", mask_phone(phone))
        else:
            log.info("[DEV SMS] to %s: %s", phone, message)
        return False
    payload = {
        "api_key": settings.termii_api_key,
        "to": phone.lstrip("+"),
        "from": settings.termii_sender_id,
        "sms": message,
        "type": "plain",
        "channel": settings.termii_channel,
    }
    url = settings.termii_base_url.rstrip("/") + "/api/sms/send"
    for attempt in (1, 2):
        try:
            resp = httpx.post(url, json=payload, timeout=15)
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code == 200 and body.get("code") == "ok":
                log.info("SMS sent to %s (id %s)", mask_phone(phone), body.get("message_id"))
                return True
            log.error("SMS to %s failed: HTTP %s %s", mask_phone(phone), resp.status_code,
                      body.get("message") or resp.text[:200])
            if resp.status_code < 500:
                return False
        except httpx.HTTPError as exc:
            log.error("SMS to %s failed: %s (attempt %s)", mask_phone(phone), exc, attempt)
    return False


def otp_message(otp: str, card_last4: str) -> str:
    return (f"Pace Delivery: your bank card ending {card_last4} is on its way. "
            f"Give this code to the rider ONLY when you receive the card: {otp}. "
            f"Do not share it with anyone else.")
