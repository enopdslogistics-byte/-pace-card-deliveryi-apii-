"""Shared business logic used by the routers."""
from typing import Optional

from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import sms, webhooks
from .models import Client, Delivery, DeliveryEvent, DeliveryStatus, utcnow
from .security import generate_otp, hash_otp


def get_client_delivery(db: Session, client: Client, delivery_id: str) -> Delivery:
    d = db.scalar(select(Delivery).where(Delivery.id == delivery_id, Delivery.client_id == client.id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")
    return d


def add_event(db: Session, delivery: Delivery, note: Optional[str] = None, actor: str = "system",
              latitude: Optional[float] = None, longitude: Optional[float] = None) -> None:
    db.add(DeliveryEvent(delivery_id=delivery.id, status=delivery.status.value, note=note,
                         actor=actor, latitude=latitude, longitude=longitude, created_at=utcnow()))


def issue_otp(delivery: Delivery) -> str:
    """Create a fresh OTP for the delivery (old one stops working). Returns the plain OTP to SMS."""
    otp = generate_otp()
    delivery.otp_hash = hash_otp(delivery.id, otp)
    delivery.otp_failed_tries = 0
    return otp


def queue_otp_sms(bg: BackgroundTasks, delivery: Delivery, otp: str) -> None:
    bg.add_task(sms.send_sms, delivery.cardholder_phone, sms.otp_message(otp, delivery.card_last4))


def webhook_payload(delivery: Delivery, event: str, note: Optional[str] = None) -> dict:
    return {
        "event": event,
        "occurred_at": utcnow().isoformat(),
        "data": {
            "delivery_id": delivery.id,
            "bank_reference": delivery.bank_reference,
            "card_reference": delivery.card_reference,
            "status": delivery.status.value,
            "attempts": delivery.attempts,
            "note": note,
            "delivered_at": delivery.delivered_at.isoformat() if delivery.delivered_at else None,
        },
    }


def queue_webhook(bg: BackgroundTasks, client: Client, delivery: Delivery, event: str,
                  note: Optional[str] = None) -> None:
    if client.webhook_url and client.webhook_secret:
        bg.add_task(webhooks.send_webhook, client.webhook_url, client.webhook_secret,
                    webhook_payload(delivery, event, note))


def set_status(db: Session, delivery: Delivery, new_status: DeliveryStatus, note: Optional[str],
               actor: str, latitude: Optional[float] = None, longitude: Optional[float] = None) -> None:
    delivery.status = new_status
    add_event(db, delivery, note=note, actor=actor, latitude=latitude, longitude=longitude)
