from datetime import date, datetime, time, timedelta
from typing import Annotated, Optional

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Client, Delivery, DeliveryStatus
from ..schemas import ReportSummary
from ..security import get_current_client

router = APIRouter(prefix="/v1/reports", tags=["Reports"])


@router.get("/summary", response_model=ReportSummary, summary="Delivery performance summary")
def summary(client: Annotated[Client, Depends(get_current_client)], db: Annotated[Session, Depends(get_db)],
            date_from: Optional[date] = None, date_to: Optional[date] = None):
    q = select(Delivery).where(Delivery.client_id == client.id)
    if date_from:
        q = q.where(Delivery.created_at >= datetime.combine(date_from, time.min))
    if date_to:
        q = q.where(Delivery.created_at < datetime.combine(date_to + timedelta(days=1), time.min))
    rows = db.scalars(q).all()

    by_status = {s.value: 0 for s in DeliveryStatus}
    hours: list[float] = []
    for d in rows:
        by_status[d.status.value] += 1
        if d.status == DeliveryStatus.DELIVERED and d.delivered_at:
            delivered = d.delivered_at.replace(tzinfo=None)
            created = d.created_at.replace(tzinfo=None)
            hours.append((delivered - created).total_seconds() / 3600)

    finished = by_status["delivered"] + by_status["returned"]
    return ReportSummary(
        date_from=date_from, date_to=date_to, total=len(rows), by_status=by_status,
        success_rate_percent=round(100 * by_status["delivered"] / finished, 1) if finished else None,
        average_delivery_hours=round(sum(hours) / len(hours), 1) if hours else None,
    )
