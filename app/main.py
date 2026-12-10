import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .database import Base, engine
from .routers import deliveries, ops, reports, webhook_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DESCRIPTION = """
API for creating and managing **debit card deliveries** with **Pace Delivery Services Limited**.

**Authentication:** send your API key in the `X-API-Key` header on every request.

**Flow:** create a delivery → Pace SMSes a one-time code (OTP) to the cardholder → the rider
collects the OTP at handover → you receive webhook updates at each step and can fetch
tracking history and proof of delivery at any time.

Statuses: `pending` → `picked_up` → `in_transit` → `out_for_delivery` → `delivered`
(or `failed_attempt` → re-attempt / `returned`). `cancelled` is possible while `pending`.
"""


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Pace Delivery Services — Card Delivery API",
    version="1.0.0",
    description=DESCRIPTION,
    lifespan=lifespan,
)

app.include_router(deliveries.router)
app.include_router(webhook_settings.router)
app.include_router(reports.router)
app.include_router(ops.router)


@app.get("/health", tags=["Health"], summary="Service health check")
def health():
    return {"status": "ok"}


_DASHBOARD = Path(__file__).parent / "static" / "dashboard.html"
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/dashboard")


@app.get("/dashboard", include_in_schema=False)
def dashboard():
    return FileResponse(_DASHBOARD, media_type="text/html", headers={
        "Cache-Control": "no-store",
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    })
