"""Handlers for home, login, verify, queue, enroll, payment, error, unknown pages."""
from __future__ import annotations

import asyncio

from patchright.async_api import Page

from bot.debug_tools import manual_takeover
from bot.logger import ts
from bot.notifier import Notifier
from bot.session import check_session, login_if_needed

_DONE = object()  # sentinel: dispatch loop exit


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------

async def handle_home(page, concert, ctx, worker_id, notifier, settings, debug):
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")
    if await check_session(page, base_url, worker_id):
        await page.goto(concert["event_url"], wait_until="domcontentloaded", timeout=30000)
    else:
        await page.goto(f"{base_url}/concert/", wait_until="domcontentloaded", timeout=30000)
    return "ok"


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

async def handle_login(page, concert, ctx, worker_id, notifier, settings, debug):
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")
    try:
        await login_if_needed(page, ctx.get("account", {}), concert, worker_id, notifier, settings)
    except Exception as e:
        print(f"{ts()} [worker {worker_id}] Auto login error: {e}")
    if not await check_session(page, base_url, worker_id):
        await manual_takeover(page, worker_id, notifier,
            "Auto login failed — log in manually then press Enter")
        return "manual"
    return "ok"


# ---------------------------------------------------------------------------
# Verify (citizen-ID submit)
# ---------------------------------------------------------------------------

async def handle_verify(page, concert, ctx, worker_id, notifier, settings, debug):
    from bot.pages.verify import do_verify
    await do_verify(page, concert, worker_id, ctx.get("account", {}), ctx=ctx, debug=debug)
    return "ok"


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------

async def handle_queue(page, concert, ctx, worker_id, notifier, settings, debug):
    from bot.pages.queue import hold_queue
    await hold_queue(page, concert, worker_id, notifier, settings.get("manual_solve_timeout", 300))
    return "ok"


# ---------------------------------------------------------------------------
# Event page (buy-button watch)
# ---------------------------------------------------------------------------

async def handle_event(page, concert, ctx, worker_id, notifier, settings, debug):
    from bot.timing import watch_for_buy_button
    await watch_for_buy_button(page, concert, worker_id=worker_id, debug=debug)
    return "ok"


# ---------------------------------------------------------------------------
# Enroll (attendee names) — booking secured, treat same as payment
# ---------------------------------------------------------------------------

async def handle_enroll(page, concert, ctx, worker_id, notifier, settings, debug):
    _announce_booking_success(worker_id, "ENROLL", page.url, ctx, notifier)
    print(f"{ts()} [worker {worker_id}] Fill attendee names in browser then close when done.")
    await asyncio.Event().wait()
    return _DONE


# ---------------------------------------------------------------------------
# Payment (manual — hold browser open)
# ---------------------------------------------------------------------------

async def handle_payment(page, concert, ctx, worker_id, notifier, settings, debug):
    _announce_booking_success(worker_id, "PAYMENT", page.url, ctx, notifier)
    print(f"{ts()} [worker {worker_id}] Complete payment in browser then close when done.")
    await asyncio.Event().wait()
    return _DONE


def _announce_booking_success(worker_id: int, stage: str, url: str, ctx: dict, notifier) -> None:
    cid = ctx.get("citizen_id_used", "")
    cid_alert = (
        f"\n*** CITIZEN ID: {cid} — THIS PERSON MUST COLLECT THE TICKET ***"
        if cid else ""
    )
    zone = ctx.get("zone_current", "")
    zone_str = f"\nZone: {zone}" if zone else ""
    picks = ctx.get("seats_secured", [])
    if picks:
        seat_labels = ", ".join(f"Row {p['row']} Seat {p['col']}" for p in picks)
        seats_str = f"\nSeats: {seat_labels}"
    else:
        seats_str = ""
    msg = f"Worker {worker_id} SEATS SECURED → {stage}!{zone_str}{seats_str}{cid_alert}"
    banner = "=" * 60
    print(f"\n{banner}\n{msg}\n{banner}\n")
    try:
        notifier.send(msg)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Error page
# ---------------------------------------------------------------------------

async def handle_error(page, concert, ctx, worker_id, notifier, settings, debug):
    import re as _re
    m = _re.search(r"errcode=(\d+)", page.url)
    errcode = m.group(1) if m else "?"
    print(f"{ts()} [worker {worker_id}] error.php errcode={errcode} — navigating back to zones")

    ctx.pop("k_val", None)
    ctx.pop("rd_id", None)
    ctx.pop("booking_prefix", None)

    zones_url = ctx.get("zones_base_url", "")
    if zones_url:
        try:
            await page.goto(zones_url, wait_until="domcontentloaded", timeout=15000)
            return "ok"
        except Exception as e:
            print(f"{ts()} [flow] goto zones_url failed: {e}")

    try:
        await page.go_back(wait_until="domcontentloaded", timeout=10000)
    except Exception as e:
        print(f"{ts()} [flow] go_back failed: {e}")
    return "ok"


# ---------------------------------------------------------------------------
# Unknown
# ---------------------------------------------------------------------------

async def handle_unknown(page, concert, ctx, worker_id, notifier, settings, debug):
    await manual_takeover(page, worker_id, notifier,
        f"Unknown page: {page.url} — navigate to the correct page then press Enter")
    return "manual"
