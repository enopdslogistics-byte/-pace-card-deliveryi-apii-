# Pace Delivery Services — Card Delivery API
## Integration Guide for OneUtility Microfinance Bank

This guide is for OneUtility MFB's technical team. It explains how to connect your platform to Pace Delivery Services Limited so you can create, track and manage debit card deliveries automatically.

Interactive documentation (try every endpoint in the browser): `https://<pace-api-domain>/docs`

---

### 1. Environments and access

| Environment | Base URL | Purpose |
|---|---|---|
| Sandbox | `https://sandbox-api.<pace-domain>` | Testing. No real riders or SMS. |
| Production | `https://api.<pace-domain>` | Live deliveries. |

Pace will issue you **one API key per environment**. Send it on every request:

```
X-API-Key: pace_live_xxxxxxxxxxxxxxxxxxxx
```

Keep the key on your server only. Never put it in a mobile app or website. If a key leaks, tell Pace and it will be blocked and replaced immediately.

All requests and responses are JSON over HTTPS.

---

### 2. How a delivery works

1. **You create a delivery request** with the cardholder's details and address.
2. **Pace SMSes a 6-digit OTP** to the cardholder's phone.
3. Pace **picks up** the card from your designated branch/office.
4. The card moves **in transit** and then **out for delivery** with a rider.
5. At the door, the cardholder gives the rider the **OTP**. The card is only marked **delivered** if the OTP is correct.
6. If delivery fails (cardholder unavailable, wrong address, etc.), Pace records a **failed attempt** and re-attempts. After **3 failed attempts** the card is **returned** to your branch.
7. You receive a **webhook** at every step and can fetch tracking history and proof of delivery at any time.

**Statuses**

| Status | Meaning |
|---|---|
| `pending` | Request received, awaiting pickup from the bank |
| `picked_up` | Card collected from the bank |
| `in_transit` | Moving to the destination city/hub |
| `out_for_delivery` | With a rider, on the way to the cardholder |
| `delivered` | Handed to the cardholder, OTP verified (final) |
| `failed_attempt` | Delivery attempt failed; will be re-attempted or returned |
| `returned` | Card returned to the bank (final) |
| `cancelled` | Cancelled by the bank before pickup (final) |

---

### 3. Endpoints

| Method | Path | What it does |
|---|---|---|
| POST | `/v1/deliveries` | Create one delivery |
| POST | `/v1/deliveries/bulk` | Create up to 500 deliveries in one call |
| GET | `/v1/deliveries` | List deliveries (filter by `status`, `state`, `created_from`, `created_to`; paginate with `page`, `page_size`) |
| GET | `/v1/deliveries/{id}` | Get one delivery |
| GET | `/v1/deliveries/by-reference/{bank_reference}` | Find a delivery by your own reference |
| PATCH | `/v1/deliveries/{id}` | Change address, phone, date or instructions (only while `pending` or after a `failed_attempt`) |
| POST | `/v1/deliveries/{id}/cancel` | Cancel (only while `pending`) |
| POST | `/v1/deliveries/{id}/resend-otp` | Send the cardholder a new OTP |
| GET | `/v1/deliveries/{id}/tracking` | Full tracking history |
| GET | `/v1/deliveries/{id}/proof` | Proof of delivery |
| GET | `/v1/reports/summary` | Counts by status, success rate, average delivery time |
| GET / PUT / DELETE | `/v1/webhook` | View, set or remove your webhook URL |
| POST | `/v1/webhook/test` | Send a test event to your webhook |

---

### 4. Create a delivery

```http
POST /v1/deliveries
X-API-Key: pace_live_xxx
Content-Type: application/json

{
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
  "preferred_delivery_date": "2026-12-15",
  "instructions": "Call before arrival",
  "return_branch": "OneUtility MFB, Head Office"
}
```

**Required:** `bank_reference`, `card_reference`, `card_last4`, `cardholder_name`, `cardholder_phone`, `address_line1`, `city`, `state`.

**Response `201 Created`:**

```json
{
  "id": "PCD-AEC49D03E4",
  "bank_reference": "OU-CARD-2026-000123",
  "status": "pending",
  "attempts": 0,
  "cardholder_phone": "+2348031234567",
  "state": "Lagos",
  "created_at": "2026-12-10T09:40:47Z",
  "...": "all other fields"
}
```

**Important rules**

- **Never send the full card number (PAN), CVV, PIN or expiry date.** Send only your internal card/batch reference and the last 4 digits. Requests that look like they contain a full card number are rejected. Unknown fields are rejected too.
- `bank_reference` must be unique. Sending the same one twice returns `409 Conflict` with the existing `delivery_id`, so it is safe to retry after a timeout.
- Phone numbers are accepted as `0803…`, `234803…` or `+234803…` and stored as `+234…`.
- `state` must be one of the 36 states or FCT ("Abuja" is accepted as FCT).

---

### 5. Bulk create

```http
POST /v1/deliveries/bulk
{ "deliveries": [ { ...same fields as above... }, { ... } ] }
```

Each item is processed on its own. One bad record does not block the rest:

```json
{
  "received": 3, "created": 2, "duplicates": 0, "failed": 1,
  "results": [
    {"index": 0, "bank_reference": "OU-1", "result": "created", "delivery_id": "PCD-…"},
    {"index": 1, "bank_reference": "OU-2", "result": "error", "errors": ["cardholder_phone: Value error, must be a valid Nigerian mobile number…"]},
    {"index": 2, "bank_reference": "OU-3", "result": "created", "delivery_id": "PCD-…"}
  ]
}
```

---

### 6. Webhooks (real-time updates)

Register your HTTPS endpoint once:

```http
PUT /v1/webhook
{ "url": "https://api.oneutilitymfb.com/pace/webhooks" }
```

The response includes a **`secret`**. It is shown only when first created or when you pass `"rotate_secret": true`. Store it safely.

Pace then sends a `POST` to your URL whenever a delivery changes:

```json
{
  "event": "delivery.delivered",
  "occurred_at": "2026-12-12T14:05:11Z",
  "data": {
    "delivery_id": "PCD-AEC49D03E4",
    "bank_reference": "OU-CARD-2026-000123",
    "card_reference": "BATCH-1207-0045",
    "status": "delivered",
    "attempts": 0,
    "note": "Delivered to Adaeze Okonkwo (OTP verified)",
    "delivered_at": "2026-12-12T14:05:11Z"
  }
}
```

Events: `delivery.created`, `delivery.updated`, `delivery.cancelled`, `delivery.picked_up`, `delivery.in_transit`, `delivery.out_for_delivery`, `delivery.failed_attempt`, `delivery.delivered`, `delivery.returned`, `webhook.test`.

**Verify every webhook.** Each request carries the header `X-Pace-Signature: sha256=<hex>`, an HMAC-SHA256 of the raw request body using your secret. Reject any request where it doesn't match.

```python
import hmac, hashlib
def is_from_pace(raw_body: bytes, header: str, secret: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)
```

```javascript
const crypto = require("crypto");
function isFromPace(rawBody, header, secret) {
  const expected = "sha256=" + crypto.createHmac("sha256", secret).update(rawBody).digest("hex");
  return crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(header));
}
```

Reply with any `2xx` status within 10 seconds. Failed deliveries are retried up to 3 times. Webhooks can arrive more than once, so use `delivery_id` + `status` to ignore duplicates. If you ever miss one, `GET /v1/deliveries/{id}` always has the current state.

---

### 7. Proof of delivery

```http
GET /v1/deliveries/PCD-AEC49D03E4/proof
```

```json
{
  "delivery_id": "PCD-AEC49D03E4",
  "recipient_name": "Adaeze Okonkwo",
  "recipient_id_type": "NIN",
  "recipient_id_last4": "1234",
  "otp_verified": true,
  "latitude": 6.4300,
  "longitude": 3.4700,
  "photo_url": null,
  "signature_url": null,
  "delivered_at": "2026-12-12T14:05:11Z"
}
```

---

### 8. Errors

| Code | Meaning |
|---|---|
| 400 | Bad request (e.g. wrong OTP during delivery) |
| 401 | Missing or invalid API key |
| 404 | Delivery not found (or belongs to another client) |
| 409 | Conflict: duplicate `bank_reference`, or the action isn't allowed in the current status |
| 413 | Bulk request too large (max 500) |
| 422 | Validation error. The response lists each field and the problem. |
| 423 | Too many wrong OTP entries; resend a new OTP |
| 5xx | Pace server error. Retry with backoff. |

Error responses look like: `{"detail": "..."}`. Validation errors list each field that failed.

---

### 9. Security and data protection

- HTTPS (TLS 1.2+) only. API keys are stored hashed by Pace.
- Each bank only ever sees its own deliveries.
- No card numbers, CVVs or PINs are accepted or stored.
- Cards are released only after the cardholder's OTP is verified. ID type and last 4 ID characters can also be recorded.
- Full audit trail of every status change.
- Personal data is processed in line with the Nigeria Data Protection Act (NDPA) 2023.
- IP whitelisting is available on request.

### 10. Go-live checklist

1. Receive sandbox API key from Pace.
2. Create test deliveries (single and bulk) and confirm you can read them back.
3. Register your webhook URL and confirm signature verification with `POST /v1/webhook/test`.
4. Walk through a full test lifecycle with Pace (pickup → delivered, and a failed → returned case).
5. Receive production API key; share production webhook URL and server IPs with Pace.
6. Go live.

**Technical contact at Pace:** [Name] · [Email] · [Phone]
