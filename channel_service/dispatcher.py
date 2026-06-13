"""
Simulates real-world message delivery for demo purposes.

For each dispatched message the dispatcher:
  1. Waits a random send delay then calls back → "sent"   (or "failed")
  2. Waits a random delivery delay then calls back → "delivered"
  3. Probabilistically continues through opened → read → clicked

All callbacks are fire-and-forget POST requests to the CRM receipt endpoint.
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone

import httpx

from channel_service.config import settings


async def simulate_delivery(log_id: str, channel: str) -> None:
    await asyncio.sleep(
        random.uniform(settings.SEND_DELAY_MIN, settings.SEND_DELAY_MAX)
    )

    if random.random() > settings.DELIVERY_SUCCESS_RATE:
        await _callback(log_id, "sent")      # sent first…
        await asyncio.sleep(0.2)
        await _callback(log_id, "failed")    # …then failed
        return

    await _callback(log_id, "sent")

    await asyncio.sleep(
        random.uniform(settings.DELIVER_DELAY_MIN, settings.DELIVER_DELAY_MAX)
    )
    await _callback(log_id, "delivered")

    if random.random() > settings.OPEN_RATE:
        return

    await asyncio.sleep(
        random.uniform(settings.ENGAGE_DELAY_MIN, settings.ENGAGE_DELAY_MAX)
    )
    await _callback(log_id, "opened")

    if random.random() > settings.READ_RATE:
        return

    await asyncio.sleep(
        random.uniform(settings.ENGAGE_DELAY_MIN, settings.ENGAGE_DELAY_MAX)
    )
    await _callback(log_id, "read")

    if random.random() > settings.CLICK_RATE:
        return

    await asyncio.sleep(
        random.uniform(settings.ENGAGE_DELAY_MIN, settings.ENGAGE_DELAY_MAX)
    )
    await _callback(log_id, "clicked")


async def _callback(log_id: str, status: str) -> None:
    payload = {
        "log_id": log_id,
        "status": status,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                f"{settings.CRM_BASE_URL}/campaigns/receipts",
                json=payload,
            )
    except Exception:
        pass  # Best-effort; if CRM is down the counter simply won't increment
