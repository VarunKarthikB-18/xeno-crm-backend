"""
Xeno Channel Service  (port 8001 by default)

Accepts dispatch requests from the CRM and simulates message delivery
by sending asynchronous status callbacks to the CRM receipt endpoint.

Run:
    uvicorn channel_service.main:app --port 8001 --reload
"""

from fastapi import FastAPI, BackgroundTasks
from pydantic import BaseModel

from channel_service.dispatcher import simulate_delivery

app = FastAPI(
    title="Xeno Channel Service",
    version="1.0.0",
    description="Simulates multi-channel message delivery with async callbacks.",
)


class DispatchRequest(BaseModel):
    log_id: str
    customer_id: str
    channel: str
    message: str


@app.get("/health", tags=["meta"])
async def health():
    return {"status": "ok", "service": "channel-service"}


@app.post("/dispatch", status_code=202)
async def dispatch(body: DispatchRequest, background_tasks: BackgroundTasks):
    """
    Accept a message for delivery and return immediately (202 Accepted).
    Delivery simulation and CRM callbacks happen in the background.
    """
    background_tasks.add_task(simulate_delivery, body.log_id, body.channel)
    return {"accepted": True, "log_id": body.log_id}
