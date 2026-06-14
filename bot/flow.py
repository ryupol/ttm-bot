import asyncio
import random
import time
from pathlib import Path
from typing import Optional
from playwright.async_api import async_playwright, Page, BrowserContext
from playwright_stealth import stealth_async
from bot.selectors import resolve
from bot.seat_picker import pick_seats
from bot.notifier import Notifier


async def _random_delay(min_ms: int, max_ms: int):
    await asyncio.sleep(random.randint(min_ms, max_ms) / 1000)


async def _debug_pause(page: Page, worker_id: int, label: str, debug: bool):
    """If debug mode on, print current URL and wait for Enter before proceeding."""
    if not debug:
        return
    print(f"\n[DEBUG worker {worker_id}] PAUSED at: {label}")
    print(f"[DEBUG] URL: {page.url}")
    print(f"[DEBUG] Open DevTools in browser window {worker_id}, inspect DOM, then press Enter here...")
    await asyncio.get_event_loop().run_in_executor(None, input, "")


async def _wait_for_sale(page: Page, concert: dict):
    from datetime import datetime, timezone
    sale_start = datetime.fromisoformat(concert["sale_start"])
    now = datetime.now(timezone.utc)
    wait_secs = (sale_start - now).total_seconds() - 5
    if wait_secs > 0:
        print(f"[flow] Sale starts in {wait_secs:.0f}s — waiting")
        await asyncio.sleep(wait_secs)

    await page.goto(concert["event_url"])
    print("[flow] Watching for buy button...")
    buy_sel = resolve(concert, "buy_now_btn")
    while True:
        try:
            await page.wait_for_selector(buy_sel, timeout=500)
            break
        except Exception:
            await page.reload()
            await asyncio.sleep(0.2)

    await _random_delay(50, 200)
    await page.click(buy_sel)


async def _handle_verify(page: Page, concert: dict, worker_id: int, account: dict):
    """
    Pass verify.php identity gate:
    1. Click citizen ID button to trigger popup
    2. Fill 13-digit citizen ID into popup input
    3. Click popup submit button
    """
    verify_pattern = concert["queue_indicators"].get("verify_url_pattern", "/verify.php")
    if verify_pattern not in page.url:
        return
    print(f"[worker {worker_id}] On verify page — filling citizen ID")
    await page.wait_for_selector("button:has-text('ยืนยันตัวตนด้วยเลขบัตรประชาชน')", timeout=5000)
    await _random_delay(100, 300)
    await page.click("button:has-text('ยืนยันตัวตนด้วยเลขบัตรประชาชน')")
    await page.wait_for_selector("input[type='text'], input[type='number'], input[type='tel']", timeout=5000)
    await _random_delay(100, 200)
    await page.fill("input[type='text'], input[type='number'], input[type='tel']", account["citizen_id"])
    await _random_delay(100, 200)
    await page.click("button[type='submit'], input[type='submit']")
    await page.wait_for_load_state("networkidle", timeout=10000)
    print(f"[worker {worker_id}] Verify page passed")


async def _handle_queue(page: Page, concert: dict, worker_id: int, notifier: Notifier, timeout: int):
    queue_pattern = concert["queue_indicators"]["queue_url_pattern"]
    captcha_sel = concert["queue_indicators"]["captcha_selector"]
    puzzle_sel = concert["queue_indicators"]["puzzle_selector"]

    if queue_pattern not in page.url:
        return

    print(f"[worker {worker_id}] In queue — holding...")
    notifier.send(f"Worker {worker_id}: in queue, holding position")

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
        await asyncio.sleep(1)

    if queue_pattern in page.url:
        raise TimeoutError(f"Worker {worker_id} stuck in queue after {timeout}s")


async def _select_zone(page: Page, concert: dict):
    for zone in concert["zone_priority"]:
        sel = resolve(concert, "zone_link", zone=zone)
        try:
            await page.wait_for_selector(sel, timeout=3000)
            await _random_delay(50, 200)
            await page.click(sel)
            print(f"[flow] Selected zone {zone}")
            return zone
        except Exception:
            print(f"[flow] Zone {zone} not available, trying next")
    raise RuntimeError("No zones available from priority list")


async def _select_seats(page: Page, concert: dict):
    seat_sel = resolve(concert, "seat_btn")
    await page.wait_for_selector(seat_sel, timeout=10000)

    seat_elements = await page.query_selector_all(seat_sel)
    available = []
    for el in seat_elements:
        row_attr = await el.get_attribute("data-row")
        col_attr = await el.get_attribute("data-col")
        seat_id = await el.get_attribute("data-seat-id") or await el.get_attribute("id") or ""
        if row_attr and col_attr:
            available.append({"row": int(row_attr), "col": int(col_attr), "id": seat_id, "el": el})

    if not available:
        for el in seat_elements[: concert["ticket_count"]]:
            await _random_delay(50, 150)
            await el.click()
        return

    total_cols = max(s["col"] for s in available) if available else 20
    picks = pick_seats(available, count=concert["ticket_count"], strategy=concert["seat_strategy"], total_cols=total_cols)
    if not picks:
        picks = available[: concert["ticket_count"]]

    for seat in picks:
        await _random_delay(50, 150)
        await seat["el"].click()
        print(f"[flow] Clicked seat row={seat['row']} col={seat['col']}")


async def _to_checkout(page: Page, concert: dict):
    try:
        qty_sel = resolve(concert, "qty_select")
        await page.select_option(qty_sel, str(concert["ticket_count"]))
    except Exception:
        pass

    await _random_delay(100, 300)
    await page.click(resolve(concert, "add_to_cart"))
    await page.wait_for_load_state("networkidle", timeout=15000)
    await _random_delay(100, 300)
    await page.click(resolve(concert, "checkout"))
    await page.wait_for_load_state("networkidle", timeout=15000)


async def run_worker(
    worker_id: int,
    account: dict,
    concert: dict,
    worker_spec: dict,
    proxy_config: Optional[dict],
    notifier: Notifier,
    settings: dict,
):
    """Full TTM flow. Stops at payment page — holds browser open for manual payment."""
    data_dir = Path(f"bot_data/worker_{worker_id}")
    data_dir.mkdir(parents=True, exist_ok=True)

    proxy = None
    if proxy_config:
        proxy = {"server": f"http://{proxy_config['host']}:{proxy_config['port']}"}

    browser_type_name = worker_spec.get("browser", "chromium")
    is_mobile = worker_spec.get("mobile", False)

    async with async_playwright() as p:
        browser_type = getattr(p, browser_type_name)
        context: BrowserContext = await browser_type.launch_persistent_context(
            user_data_dir=str(data_dir),
            headless=False,
            proxy=proxy,
            viewport={"width": 390, "height": 844} if is_mobile else {"width": 1280, "height": 900},
            user_agent=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"
                if is_mobile else None
            ),
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await stealth_async(page)

        try:
            debug = settings.get("debug", False)
            await _login_if_needed(page, account, concert, worker_id, notifier, settings)
            await _wait_for_sale(page, concert)
            await _handle_verify(page, concert, worker_id, account)
            await _debug_pause(page, worker_id, "after verify.php", debug)
            await _handle_queue(page, concert, worker_id, notifier, settings.get("manual_solve_timeout", 300))
            await _debug_pause(page, worker_id, "zones.php — inspect zone links", debug)
            await _select_zone(page, concert)
            await _debug_pause(page, worker_id, "fixed.php — inspect seat map", debug)
            await _select_seats(page, concert)
            await _debug_pause(page, worker_id, "before checkout — inspect add-to-cart button", debug)
            await _to_checkout(page, concert)

            msg = f"Worker {worker_id} reached PAYMENT page — complete payment in browser window {worker_id}"
            print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
            notifier.send(msg)

            print(f"[worker {worker_id}] Waiting for manual payment. Close browser window when done.")
            await asyncio.Event().wait()

        except Exception as e:
            print(f"[worker {worker_id}] Error: {e}")
        finally:
            await context.close()


async def _login_if_needed(page: Page, account: dict, concert: dict, worker_id: int, notifier: Notifier, settings: dict):
    await page.goto("https://www.thaiticketmajor.com/member/login.php")
    await page.wait_for_load_state("networkidle")

    try:
        await page.wait_for_selector("a[href*='/user/myticket.php']", timeout=2000)
        print(f"[worker {worker_id}] Already logged in via saved session")
        return
    except Exception:
        pass

    try:
        await page.fill("input[name='email'], input[type='email']", account["email"])
        await _random_delay(100, 300)
        await page.fill("input[name='password'], input[type='password']", account["password"])
        await _random_delay(100, 300)
        await page.click("button[type='submit'], input[type='submit']")
        await page.wait_for_load_state("networkidle")

        captcha_sel = concert["queue_indicators"]["captcha_selector"]
        try:
            await page.wait_for_selector(captcha_sel, timeout=2000)
            msg = f"Worker {worker_id}: CAPTCHA on login — solve in browser window {worker_id}"
            print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
            notifier.send(msg)
            timeout = settings.get("manual_solve_timeout", 300)
            await page.wait_for_url(lambda url: "login" not in url, timeout=timeout * 1000)
        except Exception:
            pass

        print(f"[worker {worker_id}] Logged in as {account['email']}")
    except Exception as e:
        print(f"[worker {worker_id}] Login failed: {e}")
