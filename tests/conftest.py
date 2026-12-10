import os
import tempfile

_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["DATABASE_URL"] = f"sqlite:///{_db.name}"
os.environ["PACE_ADMIN_API_KEY"] = "test-admin-key"
os.environ["APP_ENV"] = "test"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import sms, webhooks  # noqa: E402
from app.main import app  # noqa: E402

ADMIN = {"X-Admin-Key": "test-admin-key"}


@pytest.fixture(scope="session")
def api():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def outbox(monkeypatch):
    """Captures SMS and webhooks instead of sending them."""
    box = {"sms": [], "webhooks": []}
    monkeypatch.setattr(sms, "send_sms", lambda phone, msg: box["sms"].append((phone, msg)))

    def fake_webhook(url, secret, payload):
        box["webhooks"].append(payload)
        return 200
    monkeypatch.setattr(webhooks, "send_webhook", fake_webhook)
    return box


@pytest.fixture
def bank(api):
    r = api.post("/v1/ops/clients", json={"name": "OneUtility Microfinance Bank"}, headers=ADMIN)
    assert r.status_code == 201
    return {"X-API-Key": r.json()["api_key"]}


def otp_from(outbox) -> str:
    return outbox["sms"][-1][1].split("receive the card: ")[1][:6]
