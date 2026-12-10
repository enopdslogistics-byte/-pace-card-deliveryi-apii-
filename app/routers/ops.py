"""Pace-internal endpoints: onboard clients and move deliveries along (dispatch team / rider app).

Protected by the X-Admin-Key header. Never share this key with clients.
"""
from typing import Annotated, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import (ALLOWED_TRANSITIONS, Client, Delivery, DeliveryStatus,
                      ProofOfDelivery, utcnow)
from ..schemas import (ClientCreate, ClientCreated, ClientOut, DeliveryOut, OpsDeliveryDetail,
                       OpsDeliveryPage, OpsSummary, StatusUpdate)
from ..security import generate_api_key, hash_otp, hash_secret, require_admin
from .. import sms
from ..models import FINAL_STATUSES
from ..services import add_event, issue_otp, queue_otp_sms, queue_webhook, set_status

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


@router.get("/clients", response_model=list[ClientOut], summary="List all clients")
def list_clients(db: DbDep):
    return db.scalars(select(Client).order_by(Client.id)).all()


def _set_active(db: Session, client_id: int, active: bool) -> Client:
    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    client.is_active = active
    db.commit()
    return client


@router.post("/clients/{client_id}/deactivate", response_model=ClientOut, summary="Block a client's API key immediately")
def deactivate_client(client_id: int, db: DbDep):
    return _set_active(db, client_id, False)


@router.post("/clients/{client_id}/activate", response_model=ClientOut, summary="Re-enable a blocked client")
def activate_client(client_id: int, db: DbDep):
    return _set_active(db, client_id, True)


@router.get("/summary", response_model=OpsSummary, summary="Delivery counts by status (all clients)")
def ops_summary(db: DbDep, client_id: Optional[int] = None):
    q = select(Delivery.status, func.count()).group_by(Delivery.status)
    if client_id:
        q = q.where(Delivery.client_id == client_id)
    by_status = {s.value: 0 for s in DeliveryStatus}
    for st, n in db.execute(q).all():
        by_status[st.value if isinstance(st, DeliveryStatus) else str(st)] = n
    return OpsSummary(total=sum(by_status.values()), by_status=by_status, sms_enabled=sms.sms_enabled())


@router.get("/deliveries", response_model=OpsDeliveryPage, summary="All deliveries across clients (dispatch view)")
def all_deliveries(
    db: DbDep,
    status_: Annotated[Optional[DeliveryStatus], Query(alias="status")] = None,
    state: Optional[str] = None,
    client_id: Optional[int] = None,
    q: Annotated[Optional[str], Query(max_length=100, description="Search ID, bank reference, name or phone")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    query = select(Delivery)
    if status_:
        query = query.where(Delivery.status == status_)
    if state:
        query = query.where(func.lower(Delivery.state) == state.strip().lower())
    if client_id:
        query = query.where(Delivery.client_id == client_id)
    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        query = query.where(or_(
            func.lower(Delivery.id).like(term),
            func.lower(Delivery.bank_reference).like(term),
            func.lower(Delivery.cardholder_name).like(term),
            Delivery.cardholder_phone.like(term),
        ))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    items = db.scalars(query.order_by(Delivery.created_at.desc(), Delivery.id)
                       .offset((page - 1) * page_size).limit(page_size)).all()
    return OpsDeliveryPage(items=items, page=page, page_size=page_size, total=total)


@router.get("/deliveries/{delivery_id}", response_model=OpsDeliveryDetail,
            summary="One delivery with tracking history and proof of delivery")
def delivery_detail(delivery_id: str, db: DbDep):
    d = db.get(Delivery, delivery_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")
    data = OpsDeliveryDetail.model_validate(d)
    data.client_name = d.client.name
    data.allowed_next = sorted(s.value for s in ALLOWED_TRANSITIONS[d.status])
    return data


@router.post("/deliveries/{delivery_id}/resend-otp", summary="Send the cardholder a new delivery code")
def ops_resend_otp(delivery_id: str, bg: BackgroundTasks, db: DbDep):
    d = db.get(Delivery, delivery_id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")
    if d.status in FINAL_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Delivery is already '{d.status.value}'")
    otp = issue_otp(d)
    add_event(db, d, note="New delivery code sent to cardholder", actor="pace_ops")
    db.commit()
    queue_otp_sms(bg, d, otp)
    return {"message": "A new delivery code has been sent to " + sms.mask_phone(d.cardholder_phone),
            "sms_enabled": sms.sms_enabled()}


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
