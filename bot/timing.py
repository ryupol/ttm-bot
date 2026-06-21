"""Sale-time countdown and buy-button watcher."""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone, timedelta
from typing import Optional

from patchright.async_api import Page

from bot.logger import ts, log_event


async def wait_for_sale_time(page: Page, concert: dict, worker_id: int) -> None:
    """Sleep until T-60s, then spin-wait until wall clock crosses sale_time.

    sale_time formats accepted:
    - ISO 8601 with tz  e.g. '2026-06-30T10:00:00+07:00'
    - Naive local       e.g. '2026-06-30 10:00'  (assumed Asia/Bangkok)
    """
    st = concert.get("sale_time")
    if not st:
        return

    try:
        if "T" in st:
            target = datetime.fromisoformat(st)
        else:
            tz = timezone(timedelta(hours=7))
            target = datetime.strptime(st, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except Exception as e:
        print(f"{ts()} [worker {worker_id}] Bad sale_time '{st}': {e} — skipping wait")
        return

    now = datetime.now(target.tzinfo)
    delta = (target - now).total_seconds()
    if delta <= 0:
        print(f"{ts()} [worker {worker_id}] Sale time already passed, going now")
        return

    log_event(worker_id, "sale_watch_start", target=target.isoformat(), delta_s=f"{delta:.1f}")

    pre_window = 60
    if delta > pre_window:
        sleep_for = delta - pre_window
        print(f"{ts()} [worker {worker_id}] Sleeping {sleep_for:.0f}s until T-{pre_window}s ({target})")
        await asyncio.sleep(sleep_for)

    print(f"{ts()} [worker {worker_id}] Entering pre-sale 1s refresh window")
    while True:
        if datetime.now(target.tzinfo) >= target:
            break
        await asyncio.sleep(0.05)

    log_event(worker_id, "T+0", at=datetime.now(target.tzinfo).isoformat())


async def watch_for_buy_button(
    page: Page,
    concert: dict,
    worker_id: int = 0,
    debug: bool = False,
) -> None:
    """Reload page until the offline buy button appears, then click it."""
    if page.url != concert["event_url"]:
        await page.goto(concert["event_url"])

    exclude_venues = concert.get("exclude_venues", ["Live Streaming", "RERUN"])
    wait_for_sale = concert.get("wait_for_sale", False) or bool(concert.get("sale_time"))
    # 9000 * ~0.4s ≈ 60 min poll window during pre-sale
    max_refresh = 0 if debug else (9000 if wait_for_sale else 5)
    print(
        f"{ts()} [flow] Looking for offline buy button "
        f"(exclude={exclude_venues}, max_refresh={max_refresh})..."
    )

    from bot.pages.event import find_offline_buy_button, click_buy_button  # late import

    refreshes = 0
    while True:
        sel = await find_offline_buy_button(page, exclude_venues)
        if sel:
            print(f"{ts()} [flow] Buy button ready: {sel}")
            log_event(worker_id, "button_detected", refreshes=refreshes, selector=sel)
            clicked = await click_buy_button(page, sel, worker_id)
            if clicked:
                try:
                    await page.wait_for_url(
                        lambda u: "zones.php" in u or "verify.php" in u
                                  or "queue" in u or "fixed.php" in u,
                        timeout=15000,
                    )
                except Exception:
                    pass
                return
            print("[flow] Buy button click failed after retries, re-searching")

        if refreshes >= max_refresh:
            raise TimeoutError(f"No offline buy button after {refreshes} refreshes")

        await page.reload()
        refreshes += 1
        log_event(worker_id, "refresh_tick", n=refreshes)
        if wait_for_sale and concert.get("sale_time"):
            log_event(worker_id, "refresh_no_button", n=refreshes)
        # Pre-sale: aggressive 300-500ms; otherwise ~1s — both jittered
        delay = random.uniform(0.3, 0.5) if wait_for_sale else random.uniform(0.9, 1.1)
        await asyncio.sleep(delay)
