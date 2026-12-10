# Pace Delivery Services — Card Delivery API

A REST API that lets banks (starting with OneUtility Microfinance Bank) create and manage debit card deliveries with Pace Delivery Services Limited, straight from their own systems.

- **For the bank's IT team:** see [`docs/INTEGRATION_GUIDE.md`](docs/INTEGRATION_GUIDE.md).
- **Live interactive docs:** once running, open `/docs` in a browser.

## What it does

| For the bank | For Pace (internal, `X-Admin-Key`) |
|---|---|
| Create single or bulk (up to 500) delivery requests | Onboard banks and issue API keys |
| Track status and full history | See all deliveries (dispatch view) |
| Update address/phone, reschedule, cancel | Move deliveries along: picked up → in transit → out for delivery |
| Resend the cardholder's OTP | Mark delivered (**requires the cardholder's OTP**) with proof of delivery |
| Proof of delivery (recipient, ID, OTP verified, GPS) | Record failed attempts (max 3, then must return) |
| Real-time signed webhooks | Record return to bank |
| Performance report (success rate, avg delivery time) | Deactivate a client's key |

Security built in: hashed API keys, clients can only see their own data, full card numbers are rejected, OTP lockout after 5 wrong tries, HMAC-signed webhooks, audit trail of every change.

## Run it locally

Requires Python 3.11+.

```bash
pip install -r requirements.txt
cp .env.example .env            # then edit PACE_ADMIN_API_KEY
export $(grep -v '^#' .env | xargs)
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs.

Create the bank's API key:

```bash
python -m scripts.create_client "OneUtility Microfinance Bank"
```

Run the tests:

```bash
pip install -r requirements-dev.txt
pytest
```

## Run with Docker

```bash
docker build -t pace-card-api .
docker run -p 8000:8000 --env-file .env pace-card-api
```

## Before going live (production checklist)

These parts are deliberately left for Pace's developer to connect, because they depend on Pace's accounts and hosting:

1. **SMS provider.** `app/sms.py` currently only logs messages. Plug in a Nigerian SMS provider (e.g. Termii, Africa's Talking, Infobip). Without this, cardholders won't receive OTPs.
2. **Database.** Use PostgreSQL in production: set `DATABASE_URL=postgresql+psycopg://user:pass@host/db`. SQLite is for testing only. Add Alembic migrations before changing tables after launch.
3. **Hosting + HTTPS.** Deploy behind HTTPS (e.g. Render, Railway, AWS, DigitalOcean, or a Nigerian host). Set `APP_ENV=production` (this also forces HTTPS webhook URLs and stops OTPs being logged).
4. **Secrets.** Set a long random `PACE_ADMIN_API_KEY`. Keep it out of code and share it only with Pace's ops tools.
5. **Rate limiting / IP whitelisting.** Add at the gateway or load balancer (e.g. Nginx, Cloudflare).
6. **Background jobs.** Webhooks and SMS currently send right after each request. At high volume, move them to a queue (e.g. Celery/RQ with Redis) so retries survive restarts.
7. **Rider app / dispatch screen.** Pace staff and riders update deliveries through `POST /v1/ops/deliveries/{id}/status`. A simple rider app or admin dashboard can be built on top of it.
8. **Separate sandbox.** Run a second copy with its own database and keys for the bank to test against.
9. **Legal.** Data processing agreement with the bank (NDPA 2023), and confirm any CBN requirements for card handling.

## Project layout

```
app/
  main.py              app setup and docs
  config.py            settings from environment variables
  models.py            database tables and the delivery status rules
  schemas.py           request/response formats and validation
  security.py          API keys, OTPs, webhook signatures
  services.py          shared logic (events, OTPs, webhooks)
  sms.py               SMS sending (connect provider here)
  webhooks.py          outgoing signed webhooks with retries
  routers/
    deliveries.py      bank endpoints
    webhook_settings.py
    reports.py
    ops.py             Pace internal endpoints
scripts/create_client.py
tests/                 automated tests (12)
docs/INTEGRATION_GUIDE.md
```
