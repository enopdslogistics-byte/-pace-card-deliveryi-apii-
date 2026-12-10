"""Pace-internal endpoints: onboard clients and move deliveries along (dispatch team / rider app).

Protected by the X-Admin-Key header. Never share this key with clients.
"""
from typing import Annotated, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import (ALLOWED_TRANSITIONS, Client, Delivery, DeliveryStatus,
                      ProofOfDelivery, utcnow)
from ..schemas import ClientCreate, ClientCreated, DeliveryOut, DeliveryPage, StatusUpdate
from ..security import generate_api_key, hash_otp, hash_secret, require_admin
from ..services import queue_webhook, set_status

router = APIRouter(prefix="/v1/ops", tags=["Pace operations (internal)"], dependencies=[Depends(require_admin)])

DbDep = Annotated[Session, Depends(get_db)]
S = DeliveryStatus


def create_client_record(db: Session, name: str) -> tuple[Client, str]:
    api_key = generate_api_key()
    client = Client(name=name, api_key_hash=hash_secret(api_key), api_key_prefix=api_key[:14])
    db.add(client)
    db.commit()
    return client, api_key


@router.post("/clients", response_model=ClientCreated, status_code=status.HTTP_201_CREATED,
             summary="Onboard a new client (e.g. a bank) and issue its API key")
def create_client(payload: ClientCreate, db: DbDep):
    client, api_key = create_client_record(db, payload.name)
    return ClientCreated(id=client.id, name=client.name, api_key=api_key)


@router.post("/clients/{client_id}/deactivate", summary="Block a client's API key immediately")
def deactivate_client(client_id: int, db: DbDep):
    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    client.is_active = False
    db.commit()
    return {"message": f"Client '{client.name}' deactivated"}


@router.get("/deliveries", response_model=DeliveryPage, summary="All deliveries across clients (dispatch view)")
def all_deliveries(
    db: DbDep,
    status_: Annotated[Optional[DeliveryStatus], Query(alias="status")] = None,
    state: Optional[str] = None,
    client_id: Optional[int] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    q = select(Delivery)
    if status_:
        q = q.where(Delivery.status == status_)
    if state:
        q = q.where(func.lower(Delivery.state) == state.strip().lower())
    if client_id:
        q = q.where(Delivery.client_id == client_id)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    items = db.scalars(q.order_by(Delivery.created_at).offset((page - 1) * page_size).limit(page_size)).all()
    return DeliveryPage(items=items, page=page, page_size=page_size, total=total)


@router.post("/deliveries/{delivery_id}/status", response_model=DeliveryOut,
             summary="Update a delivery's status (pickup, transit, delivered with OTP, failed, returned)")
def update_status(delivery_id: str, payload: StatusUpdate, bg: BackgroundTasks, db: DbDep):
    d = db.get(Delivery, delivery_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")

    new = payload.status
    if new not in ALLOWED_TRANSITIONS[d.status]:
        allowed = ", ".join(sorted(s.value for s in ALLOWED_TRANSITIONS[d.status])) or "none (final status)"
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Cannot move from '{d.status.value}' to '{new.value}'. Allowed: {allowed}")

    note = payload.note

    if new == S.OUT_FOR_DELIVERY and d.status == S.FAILED_ATTEMPT and d.attempts >= settings.max_delivery_attempts:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Maximum of {settings.max_delivery_attempts} delivery attempts reached. "
                            "The card must be returned to the bank.")

    if new == S.FAILED_ATTEMPT:
        if not payload.failure_reason:
            raise HTTPException(422, "failure_reason is required")
        d.attempts += 1
        note = f"Delivery attempt {d.attempts} failed: {payload.failure_reason}" + (f" ({note})" if note else "")

    if new == S.DELIVERED:
        if not payload.recipient_name or not payload.otp:
            raise HTTPException(422,
                                "recipient_name and otp are required to mark a card as delivered")
        if not d.otp_hash:
            raise HTTPException(status.HTTP_409_CONFLICT, "No active OTP. Ask the bank to resend one.")
        if d.otp_failed_tries >= settings.otp_max_tries:
            raise HTTPException(status.HTTP_423_LOCKED,
                                "Too many wrong OTP entries. The bank must resend a new OTP to the cardholder.")
        if hash_otp(d.id, payload.otp) != d.otp_hash:
            d.otp_failed_tries += 1
            db.commit()
            left = settings.otp_max_tries - d.otp_failed_tries
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Wrong OTP. {left} tries left.")

        now = utcnow()
        d.delivered_at = now
        d.otp_hash = None
        db.add(ProofOfDelivery(
            delivery_id=d.id, recipient_name=payload.recipient_name, recipient_id_type=payload.recipient_id_type,
            recipient_id_last4=payload.recipient_id_last4, otp_verified=True, latitude=payload.latitude,
            longitude=payload.longitude, photo_url=payload.photo_url, signature_url=payload.signature_url,
            delivered_at=now))
        note = f"Delivered to {payload.recipient_name} (OTP verified)" + (f". {note}" if note else "")

    if new == S.RETURNED:
        d.otp_hash = None
        dest = d.return_branch or "the bank"
        note = f"Card returned to {dest}" + (f". {note}" if note else "")

    set_status(db, d, new, note, actor="pace_ops", latitude=payload.latitude, longitude=payload.longitude)
    db.commit()
    queue_webhook(bg, d.client, d, f"delivery.{new.value}", note)
    return d
