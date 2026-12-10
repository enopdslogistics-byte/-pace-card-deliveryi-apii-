"""Endpoints the bank calls to create and manage card deliveries."""
from datetime import date, datetime, time, timedelta
from typing import Annotated, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import (EDITABLE_STATUSES, FINAL_STATUSES, Client, Delivery,
                      DeliveryStatus)
from ..schemas import (BulkCreateRequest, BulkItemResult, BulkResult, CancelRequest,
                       DeliveryCreate, DeliveryOut, DeliveryPage, DeliveryUpdate,
                       MessageOut, ProofOut, TrackingOut)
from ..security import get_current_client
from ..services import (add_event, get_client_delivery, issue_otp, queue_otp_sms,
                        queue_webhook, set_status)

router = APIRouter(prefix="/v1/deliveries", tags=["Deliveries"])

ClientDep = Annotated[Client, Depends(get_current_client)]
DbDep = Annotated[Session, Depends(get_db)]


def _duplicate(existing_id: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, {
        "message": "A delivery with this bank_reference already exists",
        "delivery_id": existing_id,
    })


@router.post("", response_model=DeliveryOut, status_code=status.HTTP_201_CREATED,
             summary="Create a card delivery request")
def create_delivery(payload: DeliveryCreate, bg: BackgroundTasks, client: ClientDep, db: DbDep):
    existing = db.scalar(select(Delivery.id).where(
        Delivery.client_id == client.id, Delivery.bank_reference == payload.bank_reference))
    if existing:
        raise _duplicate(existing)

    delivery = Delivery(client_id=client.id, status=DeliveryStatus.PENDING, **payload.model_dump())
    db.add(delivery)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Delivery.id).where(
            Delivery.client_id == client.id, Delivery.bank_reference == payload.bank_reference))
        raise _duplicate(existing or "")
    otp = issue_otp(delivery)
    add_event(db, delivery, note="Delivery request received", actor="client")
    db.commit()

    queue_otp_sms(bg, delivery, otp)
    queue_webhook(bg, client, delivery, "delivery.created")
    return delivery


@router.post("/bulk", response_model=BulkResult, summary="Create many delivery requests at once")
def create_bulk(payload: BulkCreateRequest, bg: BackgroundTasks, client: ClientDep, db: DbDep):
    if len(payload.deliveries) > settings.bulk_limit:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"Maximum {settings.bulk_limit} deliveries per bulk request")

    results: list[BulkItemResult] = []
    created: list[tuple[Delivery, str]] = []
    seen_refs: set[str] = set()

    for i, raw in enumerate(payload.deliveries):
        ref = raw.get("bank_reference") if isinstance(raw, dict) else None
        try:
            item = DeliveryCreate.model_validate(raw)
        except ValidationError as exc:
            errors = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
            results.append(BulkItemResult(index=i, bank_reference=ref, result="error", errors=errors))
            continue

        existing = db.scalar(select(Delivery.id).where(
            Delivery.client_id == client.id, Delivery.bank_reference == item.bank_reference))
        if existing or item.bank_reference in seen_refs:
            results.append(BulkItemResult(index=i, bank_reference=item.bank_reference, result="duplicate",
                                          delivery_id=existing,
                                          errors=None if existing else ["bank_reference repeated in this batch"]))
            continue

        seen_refs.add(item.bank_reference)
        d = Delivery(client_id=client.id, status=DeliveryStatus.PENDING, **item.model_dump())
        db.add(d)
        db.flush()
        otp = issue_otp(d)
        add_event(db, d, note="Delivery request received (bulk)", actor="client")
        created.append((d, otp))
        results.append(BulkItemResult(index=i, bank_reference=item.bank_reference, result="created",
                                      delivery_id=d.id))

    db.commit()
    for d, otp in created:
        queue_otp_sms(bg, d, otp)
        queue_webhook(bg, client, d, "delivery.created")

    return BulkResult(
        received=len(payload.deliveries),
        created=sum(r.result == "created" for r in results),
        duplicates=sum(r.result == "duplicate" for r in results),
        failed=sum(r.result == "error" for r in results),
        results=results,
    )


@router.get("", response_model=DeliveryPage, summary="List your deliveries")
def list_deliveries(
    client: ClientDep, db: DbDep,
    status_: Annotated[Optional[DeliveryStatus], Query(alias="status")] = None,
    state: Optional[str] = None,
    created_from: Optional[date] = None,
    created_to: Optional[date] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    q = select(Delivery).where(Delivery.client_id == client.id)
    if status_:
        q = q.where(Delivery.status == status_)
    if state:
        q = q.where(func.lower(Delivery.state) == state.strip().lower())
    if created_from:
        q = q.where(Delivery.created_at >= datetime.combine(created_from, time.min))
    if created_to:
        q = q.where(Delivery.created_at < datetime.combine(created_to + timedelta(days=1), time.min))

    total = db.scalar(select(func.count()).select_from(q.subquery()))
    items = db.scalars(q.order_by(Delivery.created_at.desc(), Delivery.id)
                       .offset((page - 1) * page_size).limit(page_size)).all()
    return DeliveryPage(items=items, page=page, page_size=page_size, total=total)


@router.get("/by-reference/{bank_reference}", response_model=DeliveryOut,
            summary="Look up a delivery by your bank_reference")
def get_by_reference(bank_reference: str, client: ClientDep, db: DbDep):
    d = db.scalar(select(Delivery).where(
        Delivery.client_id == client.id, Delivery.bank_reference == bank_reference))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Delivery not found")
    return d


@router.get("/{delivery_id}", response_model=DeliveryOut, summary="Get one delivery")
def get_delivery(delivery_id: str, client: ClientDep, db: DbDep):
    return get_client_delivery(db, client, delivery_id)


@router.patch("/{delivery_id}", response_model=DeliveryOut,
              summary="Update address, phone or schedule (only while pending or after a failed attempt)")
def update_delivery(delivery_id: str, payload: DeliveryUpdate, bg: BackgroundTasks, client: ClientDep, db: DbDep):
    d = get_client_delivery(db, client, delivery_id)
    if d.status not in EDITABLE_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Cannot update a delivery that is '{d.status.value}'. "
                            f"Updates are allowed only when pending or after a failed attempt.")
    changes = payload.model_dump(exclude_unset=True)
    for field in ("address_line1", "city", "state"):
        if field in changes and changes[field] is None:
            raise HTTPException(422, f"{field} cannot be empty")
    if not changes:
        raise HTTPException(422, "No fields to update")

    phone_changed = "cardholder_phone" in changes and changes["cardholder_phone"] != d.cardholder_phone
    for k, v in changes.items():
        setattr(d, k, v)
    otp = issue_otp(d) if phone_changed else None
    add_event(db, d, note="Delivery details updated by bank: " + ", ".join(sorted(changes)), actor="client")
    db.commit()

    if otp:
        queue_otp_sms(bg, d, otp)
    queue_webhook(bg, client, d, "delivery.updated")
    return d


@router.post("/{delivery_id}/cancel", response_model=DeliveryOut,
             summary="Cancel a delivery (only before the card is picked up)")
def cancel_delivery(delivery_id: str, bg: BackgroundTasks, client: ClientDep, db: DbDep,
                    payload: Optional[CancelRequest] = None):
    d = get_client_delivery(db, client, delivery_id)
    if d.status != DeliveryStatus.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Only pending deliveries can be cancelled (current status: '{d.status.value}'). "
                            "Contact Pace operations to arrange a return.")
    note = "Cancelled by bank" + (f": {payload.reason}" if payload and payload.reason else "")
    set_status(db, d, DeliveryStatus.CANCELLED, note, actor="client")
    d.otp_hash = None
    db.commit()
    queue_webhook(bg, client, d, "delivery.cancelled", note)
    return d


@router.post("/{delivery_id}/resend-otp", response_model=MessageOut,
             summary="Send the cardholder a new delivery OTP (the old one stops working)")
def resend_otp(delivery_id: str, bg: BackgroundTasks, client: ClientDep, db: DbDep):
    d = get_client_delivery(db, client, delivery_id)
    if d.status in FINAL_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Delivery is already '{d.status.value}'")
    otp = issue_otp(d)
    add_event(db, d, note="New OTP sent to cardholder", actor="client")
    db.commit()
    queue_otp_sms(bg, d, otp)
    return MessageOut(message="A new OTP has been sent to the cardholder's phone")


@router.get("/{delivery_id}/tracking", response_model=TrackingOut, summary="Full tracking history")
def tracking(delivery_id: str, client: ClientDep, db: DbDep):
    d = get_client_delivery(db, client, delivery_id)
    return TrackingOut(delivery_id=d.id, bank_reference=d.bank_reference, status=d.status,
                       attempts=d.attempts, events=d.events)


@router.get("/{delivery_id}/proof", response_model=ProofOut, summary="Proof of delivery")
def proof(delivery_id: str, client: ClientDep, db: DbDep):
    d = get_client_delivery(db, client, delivery_id)
    if d.proof is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No proof of delivery yet — the card has not been delivered")
    return d.proof
