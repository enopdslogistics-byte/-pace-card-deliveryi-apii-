import uuid

from tests.conftest import ADMIN, otp_from


def payload(**over):
    p = {
        "bank_reference": "OU-" + uuid.uuid4().hex[:8],
        "card_reference": "BATCH-1207-0045",
        "card_last4": "4821",
        "card_type": "Verve",
        "cardholder_name": "Adaeze Okonkwo",
        "cardholder_phone": "0803 123 4567",
        "address_line1": "12 Admiralty Way",
        "city": "Lekki",
        "state": "lagos state",
        "return_branch": "Head Office",
    }
    p.update(over)
    return p


def status(api, did, **body):
    return api.post(f"/v1/ops/deliveries/{did}/status", json=body, headers=ADMIN)


def test_health(api):
    assert api.get("/health").json() == {"status": "ok"}


def test_auth_required(api):
    assert api.get("/v1/deliveries").status_code == 401
    assert api.get("/v1/deliveries", headers={"X-API-Key": "wrong"}).status_code == 401
    assert api.post("/v1/ops/clients", json={"name": "x"}).status_code == 401


def test_full_happy_path(api, bank, outbox):
    api.put("/v1/webhook", json={"url": "https://bank.example/hooks"}, headers=bank)
    r = api.post("/v1/deliveries", json=payload(), headers=bank)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "pending"
    assert d["cardholder_phone"] == "+2348031234567"
    assert d["state"] == "Lagos"
    did = d["id"]
    assert outbox["sms"][0][0] == "+2348031234567"
    otp = otp_from(outbox)

    for s in ["picked_up", "in_transit", "out_for_delivery"]:
        assert status(api, did, status=s).status_code == 200

    # wrong OTP is rejected
    r = status(api, did, status="delivered", otp="000000" if otp != "000000" else "111111", recipient_name="Adaeze")
    assert r.status_code == 400

    r = status(api, did, status="delivered", otp=otp, recipient_name="Adaeze Okonkwo",
               recipient_id_type="NIN", recipient_id_last4="1234", latitude=6.43, longitude=3.47)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "delivered"

    proof = api.get(f"/v1/deliveries/{did}/proof", headers=bank).json()
    assert proof["otp_verified"] is True and proof["recipient_name"] == "Adaeze Okonkwo"

    track = api.get(f"/v1/deliveries/{did}/tracking", headers=bank).json()
    assert [e["status"] for e in track["events"]] == [
        "pending", "picked_up", "in_transit", "out_for_delivery", "delivered"]

    events = [w["event"] for w in outbox["webhooks"]]
    assert events == ["delivery.created", "delivery.picked_up", "delivery.in_transit",
                      "delivery.out_for_delivery", "delivery.delivered"]

    # final: no more changes
    assert status(api, did, status="returned").status_code == 409


def test_duplicate_reference(api, bank, outbox):
    p = payload()
    first = api.post("/v1/deliveries", json=p, headers=bank)
    r = api.post("/v1/deliveries", json=p, headers=bank)
    assert r.status_code == 409
    assert r.json()["detail"]["delivery_id"] == first.json()["id"]
    assert api.get(f"/v1/deliveries/by-reference/{p['bank_reference']}", headers=bank).json()["id"] == first.json()["id"]


def test_validation(api, bank, outbox):
    bad = [
        payload(card_reference="5399 8312 3456 7890"),  # full PAN
        payload(cardholder_phone="12345"),
        payload(state="Atlantis"),
        payload(card_last4="48"),
        payload(preferred_delivery_date="2020-01-01"),
        payload(cvv="123"),  # unknown field
    ]
    for p in bad:
        assert api.post("/v1/deliveries", json=p, headers=bank).status_code == 422, p


def test_clients_isolated(api, bank, outbox):
    did = api.post("/v1/deliveries", json=payload(), headers=bank).json()["id"]
    other = api.post("/v1/ops/clients", json={"name": "Other Bank"}, headers=ADMIN).json()["api_key"]
    assert api.get(f"/v1/deliveries/{did}", headers={"X-API-Key": other}).status_code == 404


def test_update_and_cancel(api, bank, outbox):
    did = api.post("/v1/deliveries", json=payload(), headers=bank).json()["id"]
    r = api.patch(f"/v1/deliveries/{did}", json={"cardholder_phone": "+2349051112222", "city": "Ikeja"}, headers=bank)
    assert r.status_code == 200 and r.json()["city"] == "Ikeja"
    assert outbox["sms"][-1][0] == "+2349051112222"  # new OTP to new number

    r = api.post(f"/v1/deliveries/{did}/cancel", json={"reason": "Customer collected at branch"}, headers=bank)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert api.patch(f"/v1/deliveries/{did}", json={"city": "Yaba"}, headers=bank).status_code == 409

    did2 = api.post("/v1/deliveries", json=payload(), headers=bank).json()["id"]
    status(api, did2, status="picked_up")
    assert api.post(f"/v1/deliveries/{did2}/cancel", headers=bank).status_code == 409


def test_failed_attempts_then_return(api, bank, outbox):
    did = api.post("/v1/deliveries", json=payload(), headers=bank).json()["id"]
    status(api, did, status="picked_up")
    assert status(api, did, status="failed_attempt").status_code == 409  # must go out first
    for i in range(3):
        assert status(api, did, status="out_for_delivery").status_code == 200
        r = status(api, did, status="failed_attempt", failure_reason="Cardholder not available")
        assert r.status_code == 200 and r.json()["attempts"] == i + 1
    assert status(api, did, status="out_for_delivery").status_code == 409  # max attempts
    r = status(api, did, status="returned")
    assert r.status_code == 200 and r.json()["status"] == "returned"


def test_otp_lockout_and_resend(api, bank, outbox):
    did = api.post("/v1/deliveries", json=payload(), headers=bank).json()["id"]
    for s in ["picked_up", "out_for_delivery"]:
        status(api, did, status=s)
    real = otp_from(outbox)
    wrong = "999999" if real != "999999" else "888888"
    for _ in range(5):
        assert status(api, did, status="delivered", otp=wrong, recipient_name="X").status_code == 400
    assert status(api, did, status="delivered", otp=real, recipient_name="X").status_code == 423

    assert api.post(f"/v1/deliveries/{did}/resend-otp", headers=bank).status_code == 200
    new = otp_from(outbox)
    assert status(api, did, status="delivered", otp=new, recipient_name="Adaeze").status_code == 200


def test_bulk(api, bank, outbox):
    dup = payload()
    api.post("/v1/deliveries", json=dup, headers=bank)
    same = payload()
    items = [payload(), payload(), dup, payload(cardholder_phone="bad"), same, same]
    r = api.post("/v1/deliveries/bulk", json={"deliveries": items}, headers=bank)
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["received"], b["created"], b["duplicates"], b["failed"]) == (6, 3, 2, 1)
    assert [x["result"] for x in b["results"]] == ["created", "created", "duplicate", "error", "created", "duplicate"]


def test_list_and_report(api, outbox):
    key = api.post("/v1/ops/clients", json={"name": "Report Bank"}, headers=ADMIN).json()["api_key"]
    h = {"X-API-Key": key}
    ids = [api.post("/v1/deliveries", json=payload(state="Abuja"), headers=h).json()["id"] for _ in range(3)]
    status(api, ids[0], status="picked_up")
    status(api, ids[0], status="out_for_delivery")
    status(api, ids[0], status="delivered", otp=None, recipient_name="X")  # 422, missing otp
    page = api.get("/v1/deliveries?status=pending&page_size=2", headers=h).json()
    assert page["total"] == 2 and len(page["items"]) == 2
    assert api.get("/v1/deliveries?state=FCT", headers=h).json()["total"] == 3
    rep = api.get("/v1/reports/summary", headers=h).json()
    assert rep["total"] == 3 and rep["by_status"]["out_for_delivery"] == 1


def test_webhook_signature():
    import hashlib
    import hmac
    from app.security import sign_payload
    body = b'{"event":"x"}'
    assert sign_payload("s", body) == hmac.new(b"s", body, hashlib.sha256).hexdigest()
