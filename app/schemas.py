"""Request and response shapes (these also generate the interactive docs at /docs)."""
import re
from datetime import date, datetime
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import DeliveryStatus

LAGOS = ZoneInfo("Africa/Lagos")

NIGERIAN_STATES = [
    "Abia", "Adamawa", "Akwa Ibom", "Anambra", "Bauchi", "Bayelsa", "Benue", "Borno",
    "Cross River", "Delta", "Ebonyi", "Edo", "Ekiti", "Enugu", "FCT", "Gombe", "Imo",
    "Jigawa", "Kaduna", "Kano", "Katsina", "Kebbi", "Kogi", "Kwara", "Lagos", "Nasarawa",
    "Niger", "Ogun", "Ondo", "Osun", "Oyo", "Plateau", "Rivers", "Sokoto", "Taraba",
    "Yobe", "Zamfara",
]
_STATE_LOOKUP = {s.lower(): s for s in NIGERIAN_STATES}
_STATE_LOOKUP.update({"abuja": "FCT", "federal capital territory": "FCT", "fct abuja": "FCT"})


def normalize_phone(value: str) -> str:
    digits = re.sub(r"[\s\-()]", "", value)
    if digits.startswith("+"):
        digits = digits[1:]
    if re.fullmatch(r"234[789][01]\d{8}", digits):
        return "+" + digits
    if re.fullmatch(r"0[789][01]\d{8}", digits):
        return "+234" + digits[1:]
    raise ValueError("must be a valid Nigerian mobile number, e.g. 08031234567 or +2348031234567")


def normalize_state(value: str) -> str:
    key = re.sub(r"\s+state$", "", value.strip().lower())
    if key not in _STATE_LOOKUP:
        raise ValueError("must be one of the 36 Nigerian states or FCT")
    return _STATE_LOOKUP[key]


def check_not_full_card_number(value: str) -> str:
    if re.fullmatch(r"\d{12,19}", re.sub(r"[\s\-]", "", value)):
        raise ValueError("looks like a full card number. Never send card numbers (PAN); "
                         "send your internal card/batch reference instead")
    return value


def check_not_past(value: Optional[date]) -> Optional[date]:
    if value is not None and value < datetime.now(LAGOS).date():
        raise ValueError("cannot be in the past")
    return value


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------- Bank-facing: create / update ----------

class DeliveryCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", json_schema_extra={"example": {
        "bank_reference": "OU-CARD-2026-000123",
        "card_reference": "BATCH-1207-0045",
        "card_last4": "4821",
        "card_type": "Verve",
        "cardholder_name": "Adaeze Okonkwo",
        "cardholder_phone": "08031234567",
        "cardholder_email": "adaeze@example.com",
        "address_line1": "12 Admiralty Way",
        "address_line2": "Flat 3B",
        "landmark": "Opposite Mega Plaza",
        "city": "Lekki",
        "lga": "Eti-Osa",
        "state": "Lagos",
        "preferred_delivery_date": None,
        "instructions": "Call before arrival",
        "return_branch": "OneUtility MFB, Head Office",
    }})

    bank_reference: str = Field(min_length=1, max_length=64,
                                description="Your unique ID for this request. Re-sending the same one is rejected (409), so retries are safe.")
    card_reference: str = Field(min_length=1, max_length=64, description="Internal card/batch reference. NEVER the full card number.")
    card_last4: str = Field(pattern=r"^\d{4}$", description="Last 4 digits of the card, shown to the cardholder in the OTP SMS.")
    card_type: Optional[str] = Field(None, max_length=30, description="e.g. Verve, Mastercard, Visa")
    cardholder_name: str = Field(min_length=2, max_length=200)
    cardholder_phone: str = Field(description="Nigerian mobile number. The delivery OTP is sent here.")
    cardholder_email: Optional[str] = Field(None, max_length=200)
    address_line1: str = Field(min_length=5, max_length=300)
    address_line2: Optional[str] = Field(None, max_length=300)
    landmark: Optional[str] = Field(None, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    lga: Optional[str] = Field(None, max_length=100)
    state: str
    preferred_delivery_date: Optional[date] = None
    instructions: Optional[str] = Field(None, max_length=500)
    return_branch: Optional[str] = Field(None, max_length=200, description="Where undeliverable cards should be returned.")

    @field_validator("cardholder_phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("state")
    @classmethod
    def _state(cls, v: str) -> str:
        return normalize_state(v)

    @field_validator("card_reference")
    @classmethod
    def _card(cls, v: str) -> str:
        return check_not_full_card_number(v)

    @field_validator("preferred_delivery_date")
    @classmethod
    def _date(cls, v):
        return check_not_past(v)

    @field_validator("cardholder_email")
    @classmethod
    def _email(cls, v: Optional[str]) -> Optional[str]:
        if v and not _EMAIL_RE.match(v):
            raise ValueError("is not a valid email address")
        return v or None


class DeliveryUpdate(BaseModel):
    """Fields the bank may change while the card is still pending or after a failed attempt."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    cardholder_phone: Optional[str] = None
    address_line1: Optional[str] = Field(None, min_length=5, max_length=300)
    address_line2: Optional[str] = Field(None, max_length=300)
    landmark: Optional[str] = Field(None, max_length=200)
    city: Optional[str] = Field(None, min_length=2, max_length=100)
    lga: Optional[str] = Field(None, max_length=100)
    state: Optional[str] = None
    preferred_delivery_date: Optional[date] = None
    instructions: Optional[str] = Field(None, max_length=500)
    return_branch: Optional[str] = Field(None, max_length=200)

    @field_validator("cardholder_phone")
    @classmethod
    def _phone(cls, v):
        return normalize_phone(v) if v is not None else v

    @field_validator("state")
    @classmethod
    def _state(cls, v):
        return normalize_state(v) if v is not None else v

    @field_validator("preferred_delivery_date")
    @classmethod
    def _date(cls, v):
        return check_not_past(v)


class CancelRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=300)


class BulkCreateRequest(BaseModel):
    deliveries: list[dict] = Field(min_length=1, description="List of delivery requests, same fields as single create.")


# ---------- Responses ----------

class DeliveryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    bank_reference: str
    card_reference: str
    card_last4: str
    card_type: Optional[str]
    cardholder_name: str
    cardholder_phone: str
    cardholder_email: Optional[str]
    address_line1: str
    address_line2: Optional[str]
    landmark: Optional[str]
    city: str
    lga: Optional[str]
    state: str
    preferred_delivery_date: Optional[date]
    instructions: Optional[str]
    return_branch: Optional[str]
    status: DeliveryStatus
    attempts: int
    created_at: datetime
    updated_at: datetime
    delivered_at: Optional[datetime]


class DeliveryPage(BaseModel):
    items: list[DeliveryOut]
    page: int
    page_size: int
    total: int


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    status: str
    note: Optional[str]
    latitude: Optional[float]
    longitude: Optional[float]
    created_at: datetime


class TrackingOut(BaseModel):
    delivery_id: str
    bank_reference: str
    status: DeliveryStatus
    attempts: int
    events: list[EventOut]


class ProofOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    delivery_id: str
    recipient_name: str
    recipient_id_type: Optional[str]
    recipient_id_last4: Optional[str]
    otp_verified: bool
    latitude: Optional[float]
    longitude: Optional[float]
    photo_url: Optional[str]
    signature_url: Optional[str]
    delivered_at: datetime


class BulkItemResult(BaseModel):
    index: int
    bank_reference: Optional[str]
    result: Literal["created", "duplicate", "error"]
    delivery_id: Optional[str] = None
    errors: Optional[list[str]] = None


class BulkResult(BaseModel):
    received: int
    created: int
    duplicates: int
    failed: int
    results: list[BulkItemResult]


class ReportSummary(BaseModel):
    date_from: Optional[date]
    date_to: Optional[date]
    total: int
    by_status: dict[str, int]
    success_rate_percent: Optional[float] = Field(description="Delivered ÷ (delivered + returned)")
    average_delivery_hours: Optional[float] = Field(description="Request created → delivered")


class MessageOut(BaseModel):
    message: str


# ---------- Webhook settings ----------

class WebhookConfigIn(BaseModel):
    url: str = Field(max_length=500, description="Your HTTPS endpoint that will receive delivery events.")
    rotate_secret: bool = False

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        from .config import settings
        allowed = ("https://",) if settings.is_production else ("https://", "http://")
        if not v.startswith(allowed):
            raise ValueError("must start with https://")
        return v


class WebhookConfigOut(BaseModel):
    url: Optional[str]
    secret: Optional[str] = Field(None, description="Use this to verify the X-Pace-Signature header. Store it safely.")


class WebhookTestOut(BaseModel):
    delivered: bool
    http_status: Optional[int]


# ---------- Pace operations ----------

class ClientCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)


class ClientCreated(BaseModel):
    id: int
    name: str
    api_key: str = Field(description="Shown ONCE. Give it to the client securely.")


class ClientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    api_key_prefix: str
    is_active: bool
    webhook_url: Optional[str]
    created_at: datetime


class OpsSummary(BaseModel):
    total: int
    by_status: dict[str, int]
    sms_enabled: bool = False


class OpsDeliveryOut(DeliveryOut):
    client_id: int


class OpsDeliveryPage(BaseModel):
    items: list[OpsDeliveryOut]
    page: int
    page_size: int
    total: int


class OpsEventOut(EventOut):
    actor: str


class OpsDeliveryDetail(OpsDeliveryOut):
    client_name: Optional[str] = None
    allowed_next: list[str] = []
    events: list[OpsEventOut] = []
    proof: Optional[ProofOut] = None


class StatusUpdate(BaseModel):
    """Used by Pace staff / the rider app to move a delivery along."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    status: DeliveryStatus
    note: Optional[str] = Field(None, max_length=500)
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    # failed_attempt
    failure_reason: Optional[str] = Field(None, max_length=300)
    # delivered
    otp: Optional[str] = Field(None, pattern=r"^\d{6}$")
    recipient_name: Optional[str] = Field(None, max_length=200)
    recipient_id_type: Optional[str] = Field(None, max_length=50, description="e.g. NIN, Driver's licence, Voter's card")
    recipient_id_last4: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9]{4}$")
    photo_url: Optional[str] = Field(None, max_length=500)
    signature_url: Optional[str] = Field(None, max_length=500)
