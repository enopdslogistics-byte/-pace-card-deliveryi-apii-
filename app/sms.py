"""SMS sending.

This is a placeholder. Connect a Nigerian SMS provider here (Termii, Africa's
Talking, Infobip, etc.) by replacing the body of `send_sms` with the provider's
API call. Everything else in the app already calls this function.
"""
import logging

from .config import settings

log = logging.getLogger("pace.sms")


def mask_phone(phone: str) -> str:
    return phone[:4] + "*" * max(len(phone) - 8, 0) + phone[-4:]


def send_sms(phone: str, message: str) -> None:
    if settings.is_production:
        # Never write OTPs to production logs.
        log.warning("SMS provider not configured; message to %s NOT sent", mask_phone(phone))
    else:
        log.info("[DEV SMS] to %s: %s", phone, message)


def otp_message(otp: str, card_last4: str) -> str:
    return (f"Pace Delivery: your bank card ending {card_last4} is on its way. "
            f"Give this code to the rider ONLY when you receive the card: {otp}. "
            f"Do not share it with anyone else.")
