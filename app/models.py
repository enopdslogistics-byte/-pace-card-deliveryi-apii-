"""Database tables."""
import enum
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import (Boolean, Date, DateTime, Enum, Float, ForeignKey, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DeliveryStatus(str, enum.Enum):
    PENDING = "pending"                    # request received, awaiting pickup from bank
    PICKED_UP = "picked_up"                # card collected from the bank
    IN_TRANSIT = "in_transit"              # moving to the destination city / hub
    OUT_FOR_DELIVERY = "out_for_delivery"  # with a rider, on the way to the cardholder
    DELIVERED = "delivered"                # handed to the cardholder, OTP verified
    FAILED_ATTEMPT = "failed_attempt"      # rider could not complete delivery
    RETURNED = "returned"                  # card returned to the bank
    CANCELLED = "cancelled"                # cancelled by the bank before pickup


S = DeliveryStatus
ALLOWED_TRANSITIONS: dict[DeliveryStatus, set[DeliveryStatus]] = {
    S.PENDING: {S.PICKED_UP, S.CANCELLED},
    S.PICKED_UP: {S.IN_TRANSIT, S.OUT_FOR_DELIVERY, S.RETURNED},
    S.IN_TRANSIT: {S.OUT_FOR_DELIVERY, S.RETURNED},
    S.OUT_FOR_DELIVERY: {S.DELIVERED, S.FAILED_ATTEMPT},
    S.FAILED_ATTEMPT: {S.OUT_FOR_DELIVERY, S.RETURNED},
    S.DELIVERED: set(),
    S.RETURNED: set(),
    S.CANCELLED: set(),
}
FINAL_STATUSES = {S.DELIVERED, S.RETURNED, S.CANCELLED}
EDITABLE_STATUSES = {S.PENDING, S.FAILED_ATTEMPT}


def new_delivery_id() -> str:
    return "PCD-" + uuid.uuid4().hex[:10].upper()


class Client(Base):
    """A business customer that uses the API, e.g. OneUtility MFB."""
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    api_key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    api_key_prefix: Mapped[str] = mapped_column(String(20))
    webhook_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    webhook_secret: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (UniqueConstraint("client_id", "bank_reference", name="uq_client_bank_reference"),)

    id: Mapped[str] = mapped_column(String(20), primary_key=True, default=new_delivery_id)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)

    bank_reference: Mapped[str] = mapped_column(String(64), index=True)
    card_reference: Mapped[str] = mapped_column(String(64))
    card_last4: Mapped[str] = mapped_column(String(4))
    card_type: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)

    cardholder_name: Mapped[str] = mapped_column(String(200))
    cardholder_phone: Mapped[str] = mapped_column(String(20))
    cardholder_email: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)

    address_line1: Mapped[str] = mapped_column(String(300))
    address_line2: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    landmark: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    city: Mapped[str] = mapped_column(String(100))
    lga: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    state: Mapped[str] = mapped_column(String(50), index=True)

    preferred_delivery_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    instructions: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    return_branch: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)

    status: Mapped[DeliveryStatus] = mapped_column(
        Enum(DeliveryStatus, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e]),
        default=DeliveryStatus.PENDING, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    otp_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    otp_failed_tries: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    client: Mapped[Client] = relationship()
    events: Mapped[list["DeliveryEvent"]] = relationship(
        back_populates="delivery", order_by="DeliveryEvent.id", cascade="all, delete-orphan")
    proof: Mapped[Optional["ProofOfDelivery"]] = relationship(
        back_populates="delivery", uselist=False, cascade="all, delete-orphan")


class DeliveryEvent(Base):
    """One line in a delivery's tracking history."""
    __tablename__ = "delivery_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    delivery_id: Mapped[str] = mapped_column(ForeignKey("deliveries.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    actor: Mapped[str] = mapped_column(String(50), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    delivery: Mapped[Delivery] = relationship(back_populates="events")


class ProofOfDelivery(Base):
    __tablename__ = "proofs_of_delivery"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    delivery_id: Mapped[str] = mapped_column(ForeignKey("deliveries.id"), unique=True)
    recipient_name: Mapped[str] = mapped_column(String(200))
    recipient_id_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    recipient_id_last4: Mapped[Optional[str]] = mapped_column(String(4), nullable=True)
    otp_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    photo_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    signature_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    delivery: Mapped[Delivery] = relationship(back_populates="proof")
