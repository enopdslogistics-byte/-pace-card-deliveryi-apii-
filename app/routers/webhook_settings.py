from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from .. import webhooks
from ..database import get_db
from ..models import Client, utcnow
from ..schemas import MessageOut, WebhookConfigIn, WebhookConfigOut, WebhookTestOut
from ..security import generate_webhook_secret, get_current_client

router = APIRouter(prefix="/v1/webhook", tags=["Webhook settings"])

ClientDep = Annotated[Client, Depends(get_current_client)]
DbDep = Annotated[Session, Depends(get_db)]


@router.get("", response_model=WebhookConfigOut, summary="See your webhook URL")
def get_webhook(client: ClientDep):
    return WebhookConfigOut(url=client.webhook_url)


@router.put("", response_model=WebhookConfigOut,
            summary="Set your webhook URL (the signing secret is returned when first created or rotated)")
def set_webhook(payload: WebhookConfigIn, client: ClientDep, db: DbDep):
    new_secret = None
    if not client.webhook_secret or payload.rotate_secret:
        new_secret = generate_webhook_secret()
        client.webhook_secret = new_secret
    client.webhook_url = payload.url
    db.merge(client)
    db.commit()
    return WebhookConfigOut(url=payload.url, secret=new_secret)


@router.delete("", response_model=MessageOut, summary="Stop receiving webhooks")
def delete_webhook(client: ClientDep, db: DbDep):
    client.webhook_url = None
    db.merge(client)
    db.commit()
    return MessageOut(message="Webhook removed")


@router.post("/test", response_model=WebhookTestOut, summary="Send a test event to your webhook URL")
def test_webhook(client: ClientDep):
    if not client.webhook_url or not client.webhook_secret:
        raise HTTPException(status.HTTP_409_CONFLICT, "Set a webhook URL first")
    code = webhooks.send_webhook(client.webhook_url, client.webhook_secret,
                                 {"event": "webhook.test", "occurred_at": utcnow().isoformat(), "data": {}})
    return WebhookTestOut(delivered=code is not None and 200 <= code < 300, http_status=code)
