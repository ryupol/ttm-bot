"""run_worker — full TTM booking flow for one browser session.

Stops at the payment page and holds the browser open for manual payment.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from patchright.async_api import async_playwright, BrowserContext

from bot.browser import UA_POOL, build_launch_kwargs
from bot.debug_tools import DebugAbort, debug_pause, manual_takeover
from bot.logger import close_worker_log, log_event, open_worker_log, ts
from bot.notifier import Notifier
from bot.pages import DONE, HANDLERS, MAX_VISITS, SoldOut, classify_page
from bot.pages.fixed import select_seats
from bot.pause import PauseController
from bot.captcha import is_anti_bot_page, solve_anti_bot
from bot.session import check_session, login_if_needed
from bot.timing import wait_for_sale_time


async def run_login_worker(
    worker_id: int,
    account: dict,
    concert: dict,
    worker_spec: dict,
    notifier: Notifier,
    settings: dict,
) -> bool:
    """Login-only mode. Pre-warm browse → auto/manual login → verify session → close browser.
    Cookie persists in bot_data/worker_N/ for next booking run (~24h).
    Returns True if session confirmed, False if failed."""
    data_dir = Path(f"bot_data/worker_{worker_id}")
    data_dir.mkdir(parents=True, exist_ok=True)

    override = settings.get("browser_override")
    browser_type_name = override or worker_spec.get("browser", "chromium")
    use_chrome_channel = browser_type_name == "chrome"
    if use_chrome_channel:
        browser_type_name = "chromium"

    launch_kwargs = build_launch_kwargs(
        worker_id=worker_id,
        data_dir=str(data_dir),
        headless=settings.get("headless", False),
        proxy=None,
        browser_type_name=browser_type_name,
        use_chrome_channel=use_chrome_channel,
        browser_override=override,
    )

    async with async_playwright() as p:
        browser_type = getattr(p, browser_type_name)
        ua_variant = UA_POOL[worker_id % len(UA_POOL)]
        print(
            f"{ts()} [worker {worker_id}] LOGIN MODE — Launching {browser_type_name}"
            f"{' (chrome channel)' if launch_kwargs.get('channel') else ''}"
            f" UA-major={ua_variant['ua'].split('Chrome/')[1].split('.')[0]}"
        )

        context: BrowserContext = await browser_type.launch_persistent_context(**launch_kwargs)
        page = context.pages[0] if context.pages else await context.new_page()
        for extra in context.pages[1:]:
            try:
                await extra.close()
            except Exception:
                pass

        try:
            base_url = settings.get("base_url", "https://www.thaiticketmajor.com")
            print(f"\n{'='*60}\n{ts()} [worker {worker_id}] LOGIN PHASE (login-only mode)\n{'='*60}")

            # Run login flow (includes pre-warm + auto/manual fallback)
            await login_if_needed(page, account, concert, worker_id, notifier, settings)

            # Clear any captcha that appeared after login before session check.
            if await is_anti_bot_page(page):
                ok = await solve_anti_bot(page, worker_id, notifier, settings)
                if not ok:
                    await manual_takeover(page, worker_id, notifier, "Anti-bot captcha — solve in browser then press Enter")

            # Verify session confirmed
            confirmed = await check_session(page, base_url, worker_id)
            if not confirmed:
                # One more manual chance
                await manual_takeover(
                    page, worker_id, notifier,
                    "Login not confirmed — complete login manually then press Enter",
                )
                confirmed = await check_session(page, base_url, worker_id)

            if confirmed:
                bkk = timezone(timedelta(hours=7))
                tomorrow_midnight = (datetime.now(bkk) + timedelta(days=1)).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                expiry_str = tomorrow_midnight.strftime("%Y-%m-%d %H:%M Bangkok")
                print(f"\n{'='*60}")
                print(f"{ts()} [worker {worker_id}] ✓ LOGIN CONFIRMED")
                print(f"  Account : {account.get('email','?')}")
                print(f"  Expires : ~{expiry_str}")
                print(f"  Please verify the browser shows you are logged in.")
                print(f"{'='*60}")
                # Gate: user confirms before closing
                loop = asyncio.get_running_loop()
                try:
                    ans = await loop.run_in_executor(
                        None,
                        lambda: input(f"[worker {worker_id}] Close browser and save cookie? [y/N]: ").strip().lower()
                    )
                except Exception:
                    ans = "y"
                if ans != "y":
                    print(f"{ts()} [worker {worker_id}] Keeping browser open — Ctrl+C to exit when ready")
                    try:
                        await asyncio.Event().wait()
                    except Exception:
                        pass
                msg = (
                    f"Worker {worker_id} ✓ Cookie stored. "
                    f"Session expires ~{expiry_str}. "
                    f"Run booking before then."
                )
            else:
                msg = f"Worker {worker_id} ✗ Login failed — session not confirmed."
                print(f"{ts()} [worker {worker_id}] {msg}")

            return confirmed

        except Exception as e:
            print(f"{ts()} [worker {worker_id}] Login worker error: {e}")
            return False
        finally:
            await context.close()
            print(f"{ts()} [worker {worker_id}] Browser closed — cookie saved to {data_dir}")


async def run_worker(
    worker_id: int,
    account: dict,
    concert: dict,
    worker_spec: dict,
    notifier: Notifier,
    settings: dict,
    start_event=None,
) -> None:
    """Full TTM flow. Stops at payment page — holds browser open for manual payment."""
    data_dir = Path(f"bot_data/worker_{worker_id}")
    data_dir.mkdir(parents=True, exist_ok=True)

    override = settings.get("browser_override")
    browser_type_name = override or worker_spec.get("browser", "chromium")
    use_chrome_channel = browser_type_name == "chrome"
    if use_chrome_channel:
        browser_type_name = "chromium"

    launch_kwargs = build_launch_kwargs(
        worker_id=worker_id,
        data_dir=str(data_dir),
        headless=settings.get("headless", False),
        proxy=None,
        browser_type_name=browser_type_name,
        use_chrome_channel=use_chrome_channel,
        browser_override=override,
    )

    async with async_playwright() as p:
        browser_type = getattr(p, browser_type_name)
        ua_variant = UA_POOL[worker_id % len(UA_POOL)]
        print(
            f"{ts()} [worker {worker_id}] Launching {browser_type_name}"
            f"{' (chrome channel)' if launch_kwargs.get('channel') else ''}"
            f" UA-major={ua_variant['ua'].split('Chrome/')[1].split('.')[0]}"
        )

        context: BrowserContext = await browser_type.launch_persistent_context(**launch_kwargs)
        page = context.pages[0] if context.pages else await context.new_page()
        for extra in context.pages[1:]:
            try:
                await extra.close()
            except Exception:
                pass

        # Bind per-worker timing log
        concert_slug = concert.get("event_url", "concert").rsplit("/", 1)[-1].replace(".html", "")
        open_worker_log(worker_id, concert_slug)

        async def log_step(label: str) -> None:
            print(f"{ts()} [worker {worker_id}] STEP: {label} | url={page.url} | title={await page.title()}")

        async def screenshot(label: str) -> None:
            shots_dir = Path("debug_screenshots")
            shots_dir.mkdir(exist_ok=True)
            safe = label.replace(" ", "_")
            path = shots_dir / f"worker{worker_id}_{safe}.png"
            html_path = shots_dir / f"worker{worker_id}_{safe}.html"
            try:
                await page.screenshot(path=str(path))
                html_path.write_text(await page.content())
            except Exception as e:
                print(f"{ts()} [worker {worker_id}] Screenshot failed: {e}")
                return
            print(f"{ts()} [worker {worker_id}] Screenshot: {path}  HTML: {html_path}")

        try:
            debug = settings.get("debug", False)
            base_url = settings.get("base_url", "https://www.thaiticketmajor.com")

            # ── Phase 1: Login ────────────────────────────────────────────
            print(f"\n{'='*60}\n{ts()} [worker {worker_id}] LOGIN PHASE\n{'='*60}")
            await log_step("pre-loop: login check")
            if not await check_session(page, base_url, worker_id):
                # Booking flow — don't run full login (prewarm etc), just alert + wait.
                # Use --login mode to set up session before booking.
                print(f"{ts()} [worker {worker_id}] Not logged in — pausing for manual login")
                while not await check_session(page, base_url, worker_id):
                    await manual_takeover(
                        page, worker_id, notifier,
                        "Not logged in — log in manually in browser then press Enter",
                    )
            ready_msg = (
                f"Worker {worker_id} LOGIN READY — waiting for start signal.\n"
                f"In orchestrator terminal type: '{worker_id}' to start this worker | 'all' to start everyone | 'q' to abort"
            )
            print(f"\n{'='*60}")
            print(f"{ts()} [worker {worker_id}] {ready_msg}")
            print(f"{'='*60}\n")

            # ── Gate: wait for orchestrator release ───────────────────────
            if start_event is not None and not start_event.is_set():
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, start_event.wait)
            print(f"\n{'='*60}\n{ts()} [worker {worker_id}] BOOKING PHASE — starting\n{'='*60}")

            await wait_for_sale_time(page, concert, worker_id)

            await page.goto(concert["event_url"], wait_until="domcontentloaded", timeout=30000)
            await screenshot("start")

            pause_ctrl = PauseController(worker_id)
            pause_ctrl.start(asyncio.get_running_loop())

            ctx = {"account": account, "pause": pause_ctrl}
            visits: dict[str, int] = {}
            crash_relaunches = 0
            MAX_RELAUNCHES = 2
            last_known_url = page.url

            # ── Dispatch loop ─────────────────────────────────────────────
            while True:
                # Detect browser crash; relaunch up to MAX_RELAUNCHES
                try:
                    last_known_url = page.url
                except Exception as crash:
                    err = str(crash).lower()
                    if ("closed" in err or "target" in err) and crash_relaunches < MAX_RELAUNCHES:
                        crash_relaunches += 1
                        print(
                            f"{ts()} [worker {worker_id}] BROWSER CRASH ({crash}) — "
                            f"relaunch {crash_relaunches}/{MAX_RELAUNCHES}"
                        )
                        print(f"{ts()} [worker {worker_id}] Browser crash — relaunching")
                        try:
                            await context.close()
                        except Exception:
                            pass
                        context = await browser_type.launch_persistent_context(**launch_kwargs)
                        page = context.pages[0] if context.pages else await context.new_page()
                        try:
                            await page.goto(
                                last_known_url or concert["event_url"],
                                wait_until="domcontentloaded",
                                timeout=30000,
                            )
                        except Exception as e:
                            print(f"{ts()} [worker {worker_id}] resume goto failed: {e}")
                        continue
                    raise

                # Anytime manual pause — 'm' typed in terminal triggers this.
                # Returns None instantly when no pause active (hot path: zero cost).
                # Returns True when user paused and resolved, None when no pause active.
                pause_action = await pause_ctrl.checkpoint(page, worker_id, notifier, f"page={classify_page(page.url)}")
                if pause_action is not None:
                    visits[classify_page(page.url)] = 0
                    continue

                # Intercept anti-bot page before classifying — would otherwise land as "home" (false-positive).
                if await is_anti_bot_page(page):
                    print(f"{ts()} [worker {worker_id}] Anti-bot page in dispatch — attempting OCR solve")
                    ok = await solve_anti_bot(page, worker_id, notifier, settings)
                    if not ok:
                        await manual_takeover(page, worker_id, notifier, "Anti-bot captcha — solve in browser then press Enter")
                    continue

                kind = classify_page(page.url)
                visits[kind] = visits.get(kind, 0) + 1

                # fixed.php is the hot path — skip logging overhead; every ms matters
                if kind == "fixed":
                    print(f"{ts()} [worker {worker_id}] Page: fixed (visit #{visits[kind]}) — FAST PATH")
                    if visits[kind] > MAX_VISITS.get(kind, 2):
                        await manual_takeover(
                            page, worker_id, notifier,
                            f"Stuck on 'fixed' page {visits[kind]} times — fix manually then press Enter",
                        )
                        visits[kind] = 0
                        continue
                    result = await HANDLERS["fixed"](page, concert, ctx, worker_id, notifier, settings, debug)
                    try:
                        from bot.logger import inject_interaction_logger
                        await inject_interaction_logger(page, worker_id, classify_page(page.url))
                    except Exception:
                        pass
                    await screenshot("after_fixed")
                    if result is DONE:
                        break
                    continue

                await log_step(f"dispatch url={page.url}")
                print(f"{ts()} [worker {worker_id}] Page: {kind} (visit #{visits[kind]})")

                if visits[kind] > MAX_VISITS.get(kind, 2):
                    print(f"{ts()} [worker {worker_id}] Stuck on {kind} ×{visits[kind]} — manual takeover")
                    await manual_takeover(
                        page, worker_id, notifier,
                        f"Stuck on '{kind}' page {visits[kind]} times — fix manually then press Enter",
                    )
                    visits[kind] = 0
                    continue

                try:
                    from bot.logger import inject_interaction_logger
                    await inject_interaction_logger(page, worker_id, kind)
                except Exception:
                    pass

                result = await HANDLERS[kind](page, concert, ctx, worker_id, notifier, settings, debug)

                if "fixed.php" not in page.url:
                    await screenshot(f"after_{kind}")

                if result is DONE:
                    break

        except DebugAbort:
            print(f"{ts()} [worker {worker_id}] Aborted by user")
        except SoldOut as e:
            print(f"{ts()} [worker {worker_id}] SOLD OUT: {e}")
            await screenshot("sold_out")
        except Exception as e:
            print(f"{ts()} [worker {worker_id}] Error: {e}")
            await screenshot("error")
            await debug_pause(page, worker_id, "error — inspect page", settings.get("debug", False))
        finally:
            if settings.get("debug", False):
                print(f"{ts()} [worker {worker_id}] Debug mode — browser stays open. Ctrl+C to quit.")
                try:
                    await asyncio.Event().wait()
                except Exception:
                    pass
            close_worker_log(worker_id)
            await context.close()
