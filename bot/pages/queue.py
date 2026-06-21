"""Queue page — hold position and wait for exit."""
from __future__ import annotations

import asyncio
import random
import time

from patchright.async_api import Page

from bot.logger import ts, log_event
from bot.notifier import Notifier


async def handle_queue(page, concert, ctx, worker_id, notifier, settings, debug):
    await hold_queue(page, concert, worker_id, notifier, settings.get("manual_solve_timeout", 300))
    return "ok"


async def hold_queue(
    page: Page,
    concert: dict,
    worker_id: int,
    notifier: Notifier,
    timeout: int,
) -> None:
    """Wait in queue. Pauses on CAPTCHA/puzzle for manual solve."""
    queue_pattern = concert["queue_indicators"]["queue_url_pattern"]
    captcha_sel = concert["queue_indicators"]["captcha_selector"]
    puzzle_sel = concert["queue_indicators"]["puzzle_selector"]

    if queue_pattern not in page.url:
        return

    print(f"{ts()} [worker {worker_id}] In queue — holding...")
    log_event(worker_id, "queue_enter", url=page.url)
    print(f"{ts()} [worker {worker_id}] In queue — holding position")

    deadline = time.time() + timeout
    while queue_pattern in page.url and time.time() < deadline:
        for sel in [captcha_sel, puzzle_sel]:
            try:
                await page.wait_for_selector(sel, timeout=300)
                msg = f"Worker {worker_id}: CAPTCHA/puzzle — solve in browser window {worker_id}"
                print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
                notifier.send(msg)
                await page.wait_for_url(lambda url: queue_pattern not in url, timeout=timeout * 1000)
                return
            except Exception:
                pass
        # Jitter avoids fingerprintable fixed-cadence polling
        await asyncio.sleep(random.uniform(0.8, 1.2))

    if queue_pattern in page.url:
        raise TimeoutError(f"Worker {worker_id} stuck in queue after {timeout}s")
