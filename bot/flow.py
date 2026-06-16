import asyncio
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Optional
from patchright.async_api import async_playwright, Page, BrowserContext
from bot.seat_picker import pick_seats
from bot.notifier import Notifier
from bot.config_loader import _gen_thai_id


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


class _DebugAbort(Exception):
    pass


class _SoldOut(Exception):
    pass


async def _random_delay(min_ms: int, max_ms: int):
    await asyncio.sleep(random.randint(min_ms, max_ms) / 1000)


async def _click_with_retry(page: Page, selector: str, retries: int = 3, timeout: int = 3000, label: str = "") -> bool:
    """Wait for selector then click. Retries on timeout/stale. Returns True if clicked."""
    for attempt in range(1, retries + 1):
        try:
            await page.wait_for_selector(selector, timeout=timeout)
            await page.click(selector)
            if label:
                print(f"{_ts()} [flow] Clicked {label} (attempt {attempt})")
            return True
        except Exception as e:
            print(f"{_ts()} [flow] Click '{label or selector}' attempt {attempt}/{retries} failed: {e}")
            if attempt < retries:
                pass
    return False


async def _check_akamai_challenge(page: Page, worker_id: int, notifier=None) -> bool:
    """Detect Akamai 'I'm not a robot / Proceed' challenge popup. Pause for manual solve."""
    try:
        found = await page.evaluate("""() => {
            const txt = document.body ? document.body.innerText : '';
            return txt.includes("I'm not a robot") || txt.includes('Please confirm you') || txt.includes('Powered and protected by');
        }""")
    except Exception:
        return False
    if not found:
        return False
    msg = f"Worker {worker_id}: Akamai challenge — solve in browser (check 'I'm not a robot' + Proceed)"
    print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
    if notifier:
        try: notifier.send(msg)
        except Exception: pass
    # Wait until challenge text gone (max 5 min).
    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            still = await page.evaluate("""() => {
                const txt = document.body ? document.body.innerText : '';
                return txt.includes("I'm not a robot") || txt.includes('Please confirm you');
            }""")
            if not still:
                print(f"{_ts()} [worker {worker_id}] Akamai challenge cleared")
                return True
        except Exception:
            pass
        await asyncio.sleep(2)
    raise TimeoutError("Akamai challenge not solved in 5min")


_TTY = None

async def _manual_takeover(page: Page, worker_id: int, notifier, reason: str, timeout: int = 600) -> None:
    """Notify Telegram (text + screenshot) + wait for user to press Enter in terminal."""
    url = page.url
    msg = (
        f"Worker {worker_id} STUCK — {reason}\n"
        f"URL: {url}\n"
        f"Fix it in the browser, then press Enter in the terminal to continue."
    )
    print(f"\n{'='*60}\n{msg}\n{'='*60}\n")

    # Take screenshot + HTML dump before notifying
    shot_path = None
    try:
        shots_dir = Path("debug_screenshots")
        shots_dir.mkdir(exist_ok=True)
        safe = reason[:40].replace(' ', '_').replace('/', '_').replace(':', '_')
        shot_path = shots_dir / f"worker{worker_id}_takeover_{safe}.png"
        html_path = shots_dir / f"worker{worker_id}_takeover_{safe}.html"
        await page.screenshot(path=str(shot_path))
        html_path.write_text(await page.content())
        print(f"{_ts()} [worker {worker_id}] Takeover dump: {shot_path}  {html_path}")
    except Exception as e:
        print(f"{_ts()} [worker {worker_id}] Takeover screenshot failed: {e}")
        shot_path = None

    if notifier:
        try:
            notifier.send(msg)
        except Exception:
            pass
        if shot_path:
            try:
                notifier.send_photo(str(shot_path), caption=f"W{worker_id}: {reason[:200]}\n{url}")
            except Exception:
                pass

    def _wait():
        tty = _get_tty()
        if tty is None:
            print(f"{_ts()} [worker {worker_id}] No /dev/tty — sleeping {timeout}s for manual fix")
            time.sleep(timeout)
            return
        print(f"{_ts()} [worker {worker_id}] Press Enter when ready to continue: ", end="", flush=True)
        try:
            tty.readline()
        except Exception:
            time.sleep(timeout)

    await asyncio.get_event_loop().run_in_executor(None, _wait)
    print(f"{_ts()} [worker {worker_id}] Resuming after manual takeover (url={page.url})")


def _get_tty():
    global _TTY
    if _TTY is None or _TTY.closed:
        try:
            _TTY = open("/dev/tty", "r")
        except Exception:
            _TTY = None
    return _TTY


_LOGGER_INJECTED: set = set()
_LOGGER_KIND: dict = {}  # page_id -> current page kind string

_JS_INTERACTION_LOGGER = """
() => {
    if (window.__ttm_listeners_added) return;
    window.__ttm_listeners_added = true;
    const log = (msg) => {
        try { if (window.__ttm_log) window.__ttm_log(msg); } catch(e) {}
    };
    const describe = (el) => {
        if (!el || !el.tagName) return '?';
        const tag = el.tagName;
        const id = el.id ? '#'+el.id : '';
        const cls = el.className && typeof el.className === 'string' ? '.'+el.className.trim().replace(/\\s+/g,'.') : '';
        const text = (el.innerText || el.value || el.alt || el.title || '').toString().trim().slice(0, 60);
        const dataAttrs = [...(el.attributes||[])].filter(a=>a.name.startsWith('data-')).map(a=>a.name+'='+a.value).join(',');
        return tag + id + cls + (dataAttrs?'['+dataAttrs+']':'') + ' "' + text + '"';
    };
    ['click','mousedown','pointerdown'].forEach(ev => {
        document.addEventListener(ev, e => log(ev+' '+describe(e.target)), true);
    });
    document.addEventListener('change', e => {
        const el = e.target;
        const name = el.name ? '[name='+el.name+']' : '';
        const val = (el.value || '').slice(0, 40);
        log('change ' + el.tagName + name + ' = "' + val + '"');
    }, true);
    log('listeners_attached on ' + location.href);
}
"""

async def _inject_interaction_logger(page: Page, worker_id: int, page_kind: str = "?"):
    page_id = id(page)
    _LOGGER_KIND[page_id] = page_kind
    if page_id not in _LOGGER_INJECTED:
        def _emit(msg):
            kind = _LOGGER_KIND.get(page_id, "?")
            print(f"{_ts()} [DEBUG worker {worker_id} {kind}] USER: {msg}")
        try:
            await page.expose_function("__ttm_log", _emit)
            await page.add_init_script(_JS_INTERACTION_LOGGER)
            _LOGGER_INJECTED.add(page_id)
            print(f"{_ts()} [DEBUG worker {worker_id}] interaction logger registered")
        except Exception as e:
            print(f"{_ts()} [DEBUG worker {worker_id}] expose_function failed: {e}")
    try:
        await page.main_frame.evaluate(_JS_INTERACTION_LOGGER)
    except Exception:
        pass


async def _debug_pause(page: Page, worker_id: int, label: str, debug: bool):
    """If debug mode on, dump page state and wait for Enter (or 'd' to re-dump)."""
    if not debug:
        return
    shots_dir = Path("debug_screenshots")
    shots_dir.mkdir(exist_ok=True)
    await _inject_interaction_logger(page, worker_id, _classify_page(page.url))
    while True:
        print(f"\n[DEBUG worker {worker_id}] PAUSED at: {label}")
        print(f"{_ts()} [DEBUG] URL: {page.url}")
        try:
            print(f"{_ts()} [DEBUG] Title: {await page.title()}")
        except Exception:
            pass
        safe = label.replace(' ', '_').replace('/', '_')
        shot = shots_dir / f"worker{worker_id}_pause_{safe}.png"
        html = shots_dir / f"worker{worker_id}_pause_{safe}.html"
        try:
            await page.screenshot(path=str(shot), full_page=True)
            html.write_text(await page.content())
            print(f"{_ts()} [DEBUG] Screenshot: {shot}")
            print(f"{_ts()} [DEBUG] HTML dump: {html}")
        except Exception as e:
            print(f"{_ts()} [DEBUG] dump failed: {e}")
        print("[DEBUG] Commands: 'd' re-dump | 'c' continue | 'q' abort | (Enter = re-dump):")
        def _read_tty():
            tty = _get_tty()
            if tty is None:
                return ""
            try:
                return tty.readline()
            except Exception:
                return ""
        choice = await asyncio.get_event_loop().run_in_executor(None, _read_tty)
        choice = choice.strip().lower()
        if choice == "c":
            return
        if choice == "q":
            raise _DebugAbort("user aborted in debug")
        continue


async def _find_offline_buy_button(page: Page, exclude_venues: list[str]) -> Optional[str]:
    """Returns CSS selector for clickable offline buy button, or None.
    Tries scoped lookup (per .event-detail-item, skip live/rerun venues),
    then heuristic fallbacks against common TTM markup patterns."""
    btn_id = await page.evaluate(
        """(excludes) => {
            const items = document.querySelectorAll('.event-detail-item');
            for (const item of items) {
                const venue = item.querySelector('a.venue');
                const venueText = venue ? venue.textContent.trim() : '';
                if (excludes.some(e => venueText.toLowerCase().includes(e.toLowerCase()))) continue;
                const btn = item.querySelector('a.btn[data-button]:not([disabled])[href*="zones.php"]');
                if (btn) return btn.getAttribute('data-button');
            }
            return null;
        }""",
        exclude_venues,
    )
    if btn_id:
        return f'a.btn[data-button="{btn_id}"]'

    fallbacks = [
        'a[href*="zones.php"]:not([disabled])',
        'a.btn-buynow:not([disabled])',
        'a.btn[data-button]:not([disabled])[href*="booking"]',
    ]
    for sel in fallbacks:
        try:
            el = await page.query_selector(sel)
            if el:
                print(f"{_ts()} [flow] Heuristic match: {sel}")
                return sel
        except Exception:
            pass
    return None


async def _check_session(page: Page, base_url: str, worker_id: int) -> bool:
    """Validate logged-in by visiting homepage. Returns True if logged in."""
    if not page.url.startswith(base_url):
        await page.goto(f"{base_url}/index.html", wait_until="domcontentloaded", timeout=20000)
    try:
        await page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass
    # Logged-out marker: visible "เข้าสู่ระบบ" signin button.
    signin_btn = await page.query_selector("button.btn-signin")
    logged_in = signin_btn is None
    print(f"{_ts()} [worker {worker_id}] Session check: logged_in={logged_in}")
    return logged_in


async def _wait_for_sale_time(page: Page, concert: dict, worker_id: int):
    """If sale_time set, sleep until T-60s, then refresh every 1s until buy button shows.
    sale_time format: ISO 8601 e.g. '2026-06-30T10:00:00+07:00' or '2026-06-30 10:00' (Asia/Bangkok)."""
    from datetime import datetime, timezone, timedelta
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
        print(f"{_ts()} [worker {worker_id}] Bad sale_time '{st}': {e}, skipping wait")
        return
    now = datetime.now(target.tzinfo)
    delta = (target - now).total_seconds()
    if delta <= 0:
        print(f"{_ts()} [worker {worker_id}] Sale time passed, going now")
        return
    pre_window = 60
    if delta > pre_window:
        sleep_for = delta - pre_window
        print(f"{_ts()} [worker {worker_id}] Sleeping {sleep_for:.0f}s until T-{pre_window}s ({target})")
        await asyncio.sleep(sleep_for)
    print(f"{_ts()} [worker {worker_id}] Entering pre-sale 1s refresh window")


async def _watch_for_buy_button(page: Page, concert: dict, debug: bool = False):
    if page.url != concert["event_url"]:
        await page.goto(concert["event_url"])
    exclude_venues = concert.get("exclude_venues", ["Live Streaming", "RERUN"])
    wait_for_sale = concert.get("wait_for_sale", False) or bool(concert.get("sale_time"))
    # 9000 * ~0.4s = ~60 min poll window during pre-sale (matches old 1800 * 2s).
    max_refresh = 0 if debug else (9000 if wait_for_sale else 5)
    print(f"{_ts()} [flow] Looking for offline buy button (exclude={exclude_venues}, max_refresh={max_refresh})...")
    refreshes = 0
    while True:
        sel = await _find_offline_buy_button(page, exclude_venues)
        if sel:
            print(f"{_ts()} [flow] Buy button ready: {sel}")
            await _random_delay(50, 200)
            clicked = await _click_with_retry(page, sel, retries=3, timeout=5000, label="buy button")
            if clicked:
                # Wait for navigation away from event page (may redirect via booking domain)
                try:
                    await page.wait_for_url(
                        lambda u: "zones.php" in u or "verify.php" in u or "queue" in u or "fixed.php" in u,
                        timeout=15000
                    )
                except Exception:
                    pass  # May already be on correct page or slow redirect
                return
            print("[flow] Buy button click failed after retries, re-searching")
        if refreshes >= max_refresh:
            raise TimeoutError(f"No offline buy button after {refreshes} refreshes")
        await page.reload()
        refreshes += 1
        # Pre-sale: aggressive 300-500ms with jitter (was hardcoded 2s).
        # Cuts worst-case buy-button detection from ~2s to <500ms.
        # Jitter avoids bot-fingerprint pattern at fixed cadence.
        if wait_for_sale:
            await asyncio.sleep(random.uniform(0.3, 0.5))
        else:
            await asyncio.sleep(random.uniform(0.9, 1.1))


async def _handle_verify(page: Page, concert: dict, worker_id: int, account: dict, debug: bool = False):
    verify_pattern = concert["queue_indicators"].get("verify_url_pattern", "/verify.php")
    if verify_pattern not in page.url:
        print(f"{_ts()} [worker {worker_id}] Skipping verify — URL not on verify page ({page.url})")
        return

    # CRITICAL: TTM locks a citizen_id to a concert on first submit, even on
    # failure. Reusing the same id across retries is mandatory — never burn
    # alternates. Real id required for live runs (the holder must attend).
    real_cid = (account or {}).get("citizen_id", "").strip()
    if real_cid:
        cid = real_cid
        cid_source = "account"
    else:
        if not debug:
            raise RuntimeError(
                f"No citizen_id for account {account.get('id', '?')}. "
                "Set citizen_id_env in accounts.yaml + export the env var, "
                "or run with --debug to use a random fake id."
            )
        cid = _gen_thai_id()
        cid_source = "debug-random"

    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        print(f"{_ts()} [worker {worker_id}] Verify attempt {attempt}: citizen_id={cid} ({cid_source})")
        try:
            await page.wait_for_selector("button.verify-method-btn[data-method='thaiid']", timeout=10000)
            await _random_delay(100, 300)
            await page.click("button.verify-method-btn[data-method='thaiid']")
            await page.wait_for_selector("input#txt_verifycode", timeout=5000)
            await _random_delay(100, 200)
            await page.fill("input#txt_verifycode", "")
            await page.fill("input#txt_verifycode", cid)
            await _random_delay(300, 600)
            await page.click("button#btnconfirm")
            try:
                await page.wait_for_url(lambda url: verify_pattern not in url, timeout=10000)
                print(f"{_ts()} [worker {worker_id}] Verify passed -> {page.url}")
                return
            except Exception:
                # Same id — likely transient (slow server, JS state). Retry SAME id.
                # Never swap ids: TTM has already consumed this id for the concert.
                print(f"{_ts()} [worker {worker_id}] Still on verify after submit, retry SAME id (id is locked to concert on first submit)")
                continue
        except Exception as e:
            print(f"{_ts()} [worker {worker_id}] Verify attempt {attempt} error: {e}")
    raise RuntimeError(f"Verify failed after {max_attempts} attempts (citizen_id={cid})")


async def _handle_queue(page: Page, concert: dict, worker_id: int, notifier: Notifier, timeout: int):
    queue_pattern = concert["queue_indicators"]["queue_url_pattern"]
    captcha_sel = concert["queue_indicators"]["captcha_selector"]
    puzzle_sel = concert["queue_indicators"]["puzzle_selector"]

    if queue_pattern not in page.url:
        return

    print(f"{_ts()} [worker {worker_id}] In queue — holding...")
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
        # Jitter avoids fingerprintable fixed-cadence polling.
        await asyncio.sleep(random.uniform(0.8, 1.2))

    if queue_pattern in page.url:
        raise TimeoutError(f"Worker {worker_id} stuck in queue after {timeout}s")


async def _get_zone_order_from_popup(page: Page, concert: dict, worker_id: int) -> list:
    """Open the ที่นั่งว่าง popup once, parse seat counts, return ordered list of
    (zone_code, js_onclick_string) sorted by zone_priority then remaining available zones.
    Returns [] if popup unavailable."""
    import re as _re
    if "zones.php" not in page.url:
        print(f"{_ts()} [flow] _get_zone_order_from_popup: not on zones.php ({page.url})")
        return []

    popup_btn = await page.query_selector("button#popup-avail")
    if not popup_btn:
        print("[flow] popup-avail button not found")
        return []

    # Dismiss any open fancybox overlay (leftover from previous zone popup)
    try:
        overlay = await page.query_selector(".fancybox-overlay")
        if overlay and await overlay.is_visible():
            print("[flow] Dismissing fancybox overlay before popup click")
            await page.keyboard.press("Escape")
            await page.wait_for_selector(".fancybox-overlay", state="hidden", timeout=3000)
    except Exception:
        pass

    # Re-query button after overlay dismiss (DOM may have shifted)
    popup_btn = await page.query_selector("button#popup-avail")
    if not popup_btn:
        print("[flow] popup-avail button not found after overlay dismiss")
        return []

    print(f"{_ts()} [worker {worker_id}] Opening zone availability popup")
    loaded = False
    for attempt in range(1, 4):
        try:
            await popup_btn.click()
            await page.wait_for_selector("#popup-event-zone #avail_data", timeout=8000)
            loaded = True
            break
        except Exception as e:
            print(f"{_ts()} [flow] Zone popup attempt {attempt}/3 failed: {e}")
    if not loaded:
        print("[flow] Zone popup failed to load after 3 attempts")
        return []

    rows = await page.query_selector_all("#avail_data tbody tr")
    zone_seats = []
    for row in rows:
        onclick = await row.get_attribute("onclick") or ""
        m = _re.search(r"gonextstep\('([^']+)','(\w+)'", onclick)
        if not m:
            continue
        page_file, zcode = m.group(1), m.group(2)
        tds = await row.query_selector_all("td a")
        count = 0
        if tds:
            try:
                count = int((await tds[-1].inner_text()).strip())
            except ValueError:
                pass
        zone_seats.append((zcode, count, page_file))

    print(f"{_ts()} [flow] Zone availability: { {z: c for z, c, _ in zone_seats} }")

    available = [(z, c, pf) for z, c, pf in zone_seats if c > 0]
    if not available:
        raise _SoldOut("All zones show 0 seats in popup table")

    # Order: priority matches first, then remaining available
    priority = concert.get("zone_priority") or []
    ordered = []
    seen = set()
    for pref in priority:
        for z, c, pf in available:
            if (z == pref or z.startswith(pref)) and z not in seen:
                ordered.append((z, pf))
                seen.add(z)
    for z, c, pf in available:
        if z not in seen:
            ordered.append((z, pf))
            seen.add(z)

    print(f"{_ts()} [flow] Zone try order: {[z for z, _ in ordered]}")
    return ordered


async def _select_zone(page: Page, concert: dict):
    import re as _re
    if "zones.php" not in page.url:
        print(f"{_ts()} [flow] Skipping zone select — not on zones.php ({page.url})")
        return None

    await page.wait_for_load_state("domcontentloaded", timeout=10000)

    # Primary: use popup-avail modal which shows live seat counts per zone.
    popup_btn = await page.query_selector("button#popup-avail")
    if popup_btn:
        print("[flow] Opening ที่นั่งว่าง (available seats) popup")
        await popup_btn.click()
        try:
            await page.wait_for_selector("#popup-event-zone #avail_data", timeout=8000)
        except Exception:
            print("[flow] Modal did not load, falling back to image map")
            popup_btn = None

    if popup_btn:
        rows = await page.query_selector_all("#avail_data tbody tr")
        zone_seats = []  # list of (zone_code, seat_count, tr_element)
        for row in rows:
            onclick = await row.get_attribute("onclick") or ""
            m = _re.search(r"gonextstep\('fixed\.php','(\w+)'", onclick)
            if not m:
                continue
            zcode = m.group(1)
            tds = await row.query_selector_all("td a")
            count = 0
            if tds:
                try:
                    count = int((await tds[-1].inner_text()).strip())
                except ValueError:
                    count = 0
            zone_seats.append((zcode, count, row))
        print(f"{_ts()} [flow] Zone availability: { {z: c for z, c, _ in zone_seats} }")

        # Filter zones with available seats
        available = [(z, c, r) for z, c, r in zone_seats if c > 0]
        if not available:
            raise _SoldOut("All zones show 0 seats in popup table")

        # Pick zone matching priority (prefix match). Fall back to first available.
        chosen = None
        for pref in (concert.get("zone_priority") or []):
            for z, c, r in available:
                if z == pref or z.startswith(pref):
                    chosen = (z, r)
                    break
            if chosen:
                break
        if not chosen:
            # No priority match — pick first zone with seats
            z, c, r = available[0]
            chosen = (z, r)

        zcode, row_el = chosen
        print(f"{_ts()} [flow] Selecting zone {zcode} via popup table")
        await _random_delay(50, 200)
        # gonextstep is in page scope; trigger via tr.click() dispatched through JS
        nav_ok = await row_el.evaluate("""(tr) => {
            try {
                tr.click();
                return 'click';
            } catch(e) {
                return 'err:' + e.message;
            }
        }""")
        print(f"{_ts()} [flow] zone row click result: {nav_ok}")
        try:
            await page.wait_for_url(lambda u: "fixed.php" in u, timeout=15000)
        except Exception:
            await page.wait_for_load_state("domcontentloaded", timeout=10000)
        return zcode

    # Fallback: image-map <area> click (no live seat count, but works if popup unavailable).
    print("[flow] popup-avail not found — falling back to image map areas")
    for _ in range(20):
        all_areas = await page.query_selector_all("area[onclick*='selectzone']")
        if all_areas:
            break
        await asyncio.sleep(0.5)

    available_zones = []
    for a in all_areas:
        href = await a.get_attribute("href") or ""
        parts = href.rsplit("#", 1)
        if len(parts) == 2 and parts[1]:
            available_zones.append((parts[1], a))
    print(f"{_ts()} [flow] Image-map zones: {[z for z, _ in available_zones]}")

    if not available_zones:
        body_txt = await page.evaluate("() => document.body ? document.body.innerText : ''")
        if "sold out" in body_txt.lower() or "เต็ม" in body_txt or "หมด" in body_txt:
            raise _SoldOut("All zones sold out (text marker)")

    for pref in (concert.get("zone_priority") or []):
        for zcode, el in available_zones:
            if zcode == pref or zcode.startswith(pref):
                await _random_delay(50, 200)
                href_full = await el.get_attribute("href")
                ok = await el.evaluate("""(area) => {
                    try {
                        if (typeof area.onclick === 'function') { area.onclick(new MouseEvent('click', {bubbles:true})); return 'onclick'; }
                        area.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true}));
                        return 'dispatch';
                    } catch (e) { return 'err:'+e.message; }
                }""")
                print(f"{_ts()} [flow] image-map zone click via {ok}, href={href_full}")
                try:
                    await page.wait_for_url(lambda u: "fixed.php" in u, timeout=10000)
                except Exception:
                    await page.wait_for_load_state("domcontentloaded", timeout=10000)
                return zcode

    # Last resort: pick first image-map area regardless of priority
    if available_zones:
        zcode, el = available_zones[0]
        await el.evaluate("(area) => { try { area.onclick(new MouseEvent('click',{bubbles:true})); } catch(e) { area.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true})); } }")
        try:
            await page.wait_for_url(lambda u: "fixed.php" in u, timeout=10000)
        except Exception:
            await page.wait_for_load_state("domcontentloaded", timeout=10000)
        return zcode

    raise RuntimeError(f"No zones available; priority={concert.get('zone_priority')}")


# Full seat-pick algorithm in JS. Runs inside wait_for_function — fires immediately when
# seat DOM appears, picks and clicks without any Python round-trip in between.
_JS_PICK_AND_CLICK = """
(params) => {
    const { want, strategy } = params;

    const available = Array.from(document.querySelectorAll("div[id^='checkseat-'].seatuncheck"));
    if (!available.length) return null;  // keep polling

    // Uncheck stale from previous attempt
    document.querySelectorAll("div[id^='checkseat-'].seatchecked").forEach(el => el.click());

    // Parse seat coords from data-seat="RowLabel-ColNum"
    const seats = [];
    for (const el of available) {
        const parts = (el.getAttribute('data-seat') || '').split('-');
        if (parts.length >= 2 && /^\\d+$/.test(parts[1]))
            seats.push({ id: el.id, rowLabel: parts[0], col: parseInt(parts[1]) });
    }
    if (!seats.length) return { status: 'no_seats' };

    // Map row labels → numeric index (alphabetical sort = natural row order)
    const rowLabels = [...new Set(seats.map(s => s.rowLabel))].sort();
    const labelToIdx = Object.fromEntries(rowLabels.map((lbl, i) => [lbl, i + 1]));
    const seatsIdx = seats.map(s => ({ ...s, row: labelToIdx[s.rowLabel] }));

    const totalCols = Math.max(...seatsIdx.map(s => s.col));
    const midCol = totalCols / 2.0;

    // Filter avoid_rows
    const avoidSet = new Set(strategy.avoid_rows || []);
    const filtered = seatsIdx.filter(s => !avoidSet.has(s.rowLabel) && !avoidSet.has(s.row));
    if (!filtered.length) return { status: 'no_seats' };

    // Group by row
    const byRow = {};
    for (const s of filtered) (byRow[s.row] = byRow[s.row] || []).push(s);
    const allRows = Object.keys(byRow).map(Number).sort((a, b) => a - b);
    const midRow = (allRows[0] + allRows[allRows.length - 1]) / 2.0;

    // Row order: prefer_rows first, then rest sorted center-out if prefer_center
    const preferSet = new Set(strategy.prefer_rows || []);
    const preferCenter = strategy.prefer_center !== false;
    const priorityRows = allRows.filter(r => preferSet.has(r) || preferSet.has(rowLabels[r - 1]));
    const prioritySet = new Set(priorityRows);
    let extraRows = allRows.filter(r => !prioritySet.has(r));
    if (preferCenter) extraRows.sort((a, b) => Math.abs(a - midRow) - Math.abs(b - midRow));
    const rowOrder = [...priorityRows, ...extraRows];

    const target = Math.min(want, filtered.length);

    // Best contiguous run of `count` seats in a row, closest to midCol
    function bestRun(rowSeats, count) {
        const sorted = [...rowSeats].sort((a, b) => a.col - b.col);
        let best = null, bestScore = Infinity;
        for (let i = 0; i <= sorted.length - count; i++) {
            let ok = true;
            for (let j = i; j < i + count - 1; j++) {
                if (sorted[j + 1].col - sorted[j].col !== 1) { ok = false; break; }
            }
            if (!ok) continue;
            const center = (sorted[i].col + sorted[i + count - 1].col) / 2.0;
            const score = Math.abs(center - midCol);
            if (score < bestScore) { bestScore = score; best = sorted.slice(i, i + count); }
        }
        return best;
    }

    let picks = null;
    for (const row of rowOrder) {
        picks = bestRun(byRow[row], target);
        if (picks) break;
    }
    // Fallback: largest partial contiguous run
    if (!picks) {
        for (const row of rowOrder) {
            for (let cnt = target - 1; cnt >= 1; cnt--) {
                picks = bestRun(byRow[row], cnt);
                if (picks) break;
            }
            if (picks) break;
        }
    }
    if (!picks || !picks.length) return { status: 'no_picks' };

    try {
        // TTM binds seat-toggle to mousedown (not click) — fire full event sequence.
        // Native el.click() flips visual class but doesn't register server-side selection.
        const fireClickSequence = (el) => {
            if (!el) return false;
            const opts = { bubbles: true, cancelable: true, view: window, button: 0 };
            el.dispatchEvent(new MouseEvent('mousedown', opts));
            el.dispatchEvent(new MouseEvent('mouseup', opts));
            el.dispatchEvent(new MouseEvent('click', opts));
            return true;
        };

        picks.forEach(p => fireClickSequence(document.getElementById(p.id)));
        window.__ttm_picked = picks.map(p => p.id);

        // Confirm: visible button is whichever is laid out (desktop vs mobile)
        const btns = [document.querySelector('a#booknow'), document.querySelector('a#bookmnow')].filter(Boolean);
        if (!btns.length) return { status: 'no_confirm_btn' };
        const visible = btns.find(b => b.offsetParent !== null) || btns[0];
        fireClickSequence(visible);
        window.__ttm_confirmed_at = Date.now();

        return { status: 'confirmed', picks: picks.map(p => ({ id: p.id, row: p.rowLabel, col: p.col })) };
    } catch (e) {
        return { status: 'js_error', error: e.message, stack: (e.stack||'').slice(0,400) };
    }
}
"""


async def _select_seats(page: Page, concert: dict):
    """Pick seats and confirm. Retries within zone if confirm fails (seats grabbed mid-click).
    Raises _SoldOut only when zone is truly exhausted."""
    if "fixed.php" not in page.url:
        print(f"{_ts()} [flow] Skipping seat select — not on fixed.php ({page.url})")
        return

    # Capture browser console errors so we can see if the click handler logs anything.
    if not getattr(page, "_ttm_console_attached", False):
        page.on("console", lambda msg: print(f"{_ts()} [browser console.{msg.type}] {msg.text}"))
        page.on("pageerror", lambda exc: print(f"{_ts()} [browser pageerror] {exc}"))
        page.on("dialog", lambda d: print(f"{_ts()} [browser dialog] type={d.type} msg={d.message}") or asyncio.create_task(d.dismiss()))
        page._ttm_console_attached = True

    # Skip wait_for_load_state — analytics scripts can take seconds and we don't need them.
    # The wait_for_function below polls the seat DOM directly, fires the moment seats render.

    want = concert["ticket_count"]
    max_retries = 5
    params = {"want": want, "strategy": concert["seat_strategy"]}

    for attempt in range(1, max_retries + 1):
        # Step 1: wait for at least one seatuncheck to appear (DOM-only check, no side effects).
        # 50ms polling = fire pick within 50ms of seats appearing.
        t0 = time.time()
        print(f"{_ts()} [flow] _select_seats entry, polling for seat DOM...")
        try:
            await page.wait_for_function(
                "() => document.querySelectorAll(\"div[id^='checkseat-'].seatuncheck\").length > 0",
                timeout=15000,
                polling=50,
            )
            print(f"{_ts()} [flow] seat DOM appeared after {time.time()-t0:.2f}s")
        except Exception as e:
            if "fixed.php" not in page.url:
                print(f"{_ts()} [flow] page navigated mid-wait — likely success: {page.url}")
                return
            try:
                fail_diag = await page.evaluate("""() => {
                    const uncheck = document.querySelectorAll("div[id^='checkseat-'].seatuncheck").length;
                    const checked = document.querySelectorAll("div[id^='checkseat-'].seatchecked").length;
                    const all = document.querySelectorAll("div[id^='checkseat-']").length;
                    return { url: location.href, uncheck, checked, all };
                }""")
                print(f"{_ts()} [flow] seat-wait timeout diag: {fail_diag}")
            except Exception:
                pass
            raise _SoldOut(f"No available seats on fixed.php: {e}")

        # Step 2: run pick+click once. evaluate returns immediately with result;
        # don't fight wait_for_function's polling loop while click side-effects fire.
        try:
            result = await page.evaluate(_JS_PICK_AND_CLICK, params)
        except Exception as e:
            if "fixed.php" not in page.url:
                print(f"{_ts()} [flow] evaluate interrupted — page navigated to {page.url}")
                return
            print(f"{_ts()} [flow] evaluate failed: {e}")
            raise _SoldOut(f"Pick evaluate failed: {e}")

        status = result.get("status") if isinstance(result, dict) else "unknown"

        if status in ("no_seats", "no_picks"):
            raise _SoldOut(f"Seat picker: {status}")
        if status == "no_confirm_btn":
            raise _SoldOut("confirm button not found — zone may be sold out")
        if status == "js_error":
            print(f"{_ts()} [flow] Picker JS error: {result.get('error')} stack={result.get('stack')}")
            raise _SoldOut(f"Picker JS error: {result.get('error')}")
        if status != "confirmed":
            print(f"{_ts()} [flow] Unexpected picker result: {result}")

        picks = result.get("picks", []) if isinstance(result, dict) else []
        print(f"{_ts()} [flow] Seats picked+clicked (attempt {attempt}): {[(p['row'], p['col']) for p in picks]}")

        # Wait up to 10s for redirect — give server time to process even on slow connections
        try:
            await page.wait_for_url(lambda u: "fixed.php" not in u, timeout=10000)
            print(f"{_ts()} [flow] Confirm success — navigated to {page.url}")
            return
        except Exception:
            pass

        if "fixed.php" not in page.url:
            print(f"{_ts()} [flow] Confirm success (late) — {page.url}")
            return

        print(f"{_ts()} [flow] Still on fixed.php after confirm (attempt {attempt}) — seats taken, re-picking")

    raise _SoldOut(f"Zone: couldn't secure seats after {max_retries} intra-zone retries")


async def _to_checkout(page: Page, concert: dict):
    # Seat confirm already clicked in _select_seats. Wait for redirect to paymentall.php.
    if "paymentall.php" in page.url:
        print(f"{_ts()} [flow] Already on payment: {page.url}")
        return
    try:
        await page.wait_for_url(lambda u: "paymentall.php" in u or "payment" in u.lower(), timeout=20000)
    except Exception:
        pass
    print(f"{_ts()} [flow] Checkout URL: {page.url}")


# ---------------------------------------------------------------------------
# Page-dispatch engine
# ---------------------------------------------------------------------------

_DONE = object()  # sentinel: dispatch loop exit

def _classify_page(url: str) -> str:
    if "signin.php" in url or "/user/login" in url:        return "login"
    if "verify_condition.php" in url:                      return "verify_condition"
    if "verify.php" in url:                                 return "verify"
    if "/queue" in url:                                     return "queue"
    if "zones.php" in url:                                  return "zones"
    if "fixed.php" in url:                                  return "fixed"
    if "paymentall.php" in url:                             return "payment"
    if "error.php" in url:                                  return "error"
    if "performance/" in url:                               return "event"
    if "index.html" in url or url.rstrip("/").endswith((".com", ".com/")):
        return "home"
    return "unknown"


_MAX_VISITS = {
    "login":            2,
    "verify_condition": 2,
    "verify":           3,
    "queue":            1,
    "zones":            3,
    "fixed":            5,
    "payment":          1,
    "error":            2,
    "home":             2,
    "event":            3,
    "unknown":          1,
}


async def _h_home(page, concert, ctx, worker_id, notifier, settings, debug):
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")
    if await _check_session(page, base_url, worker_id):
        # Logged in — go to event page
        await page.goto(concert["event_url"], wait_until="domcontentloaded", timeout=30000)
    else:
        await page.goto(f"{base_url}/user/signin.php", wait_until="domcontentloaded", timeout=30000)
    return "ok"


async def _h_login(page, concert, ctx, worker_id, notifier, settings, debug):
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")
    try:
        await _login_if_needed(page, ctx.get("account", {}), concert, worker_id, notifier, settings)
    except Exception as e:
        print(f"{_ts()} [worker {worker_id}] Auto login error: {e}")
    if not await _check_session(page, base_url, worker_id):
        await _manual_takeover(page, worker_id, notifier,
            "Auto login failed — log in manually then press Enter")
        return "manual"
    return "ok"


async def _h_verify(page, concert, ctx, worker_id, notifier, settings, debug):
    await _handle_verify(page, concert, worker_id, ctx.get("account", {}), debug=debug)
    return "ok"


async def _h_queue(page, concert, ctx, worker_id, notifier, settings, debug):
    await _handle_queue(page, concert, worker_id, notifier,
                        settings.get("manual_solve_timeout", 300))
    return "ok"


async def _h_event(page, concert, ctx, worker_id, notifier, settings, debug):
    await _watch_for_buy_button(page, concert, debug=debug)
    return "ok"


async def _h_zones(page, concert, ctx, worker_id, notifier, settings, debug):
    """Open availability popup, pick next untried zone row, click its <tr> directly
    so gonextstep() fires in page scope while popup is still open."""
    import re as _re

    zones_tried: set = ctx.setdefault("zones_tried", set())
    ctx["zones_base_url"] = page.url

    # --- Pick round if URL missing rdId or page exposes #rdId dropdown ---
    # Without rdId the popup never populates (avail_data ajax needs round).
    if "rdId=" not in page.url:
        try:
            sel_el = await page.query_selector("select#rdId, select[name='rdId']")
            if sel_el:
                options = await page.evaluate(
                    """() => {
                        const s = document.querySelector("select#rdId, select[name='rdId']");
                        if (!s) return [];
                        return [...s.options].map(o => ({value: o.value, text: o.text.trim()}));
                    }"""
                )
                real = [o for o in options if o["value"] and "select" not in o["text"].lower()]
                if real:
                    idx = max(1, int(concert.get("round_index", 1))) - 1
                    idx = min(idx, len(real) - 1)
                    chosen = real[idx]
                    print(f"{_ts()} [flow] zones: selecting round '{chosen['text']}' (value={chosen['value']})")
                    await page.select_option("select#rdId, select[name='rdId']", chosen["value"])
                    # Page reloads with rdId param. Wait for URL update.
                    try:
                        await page.wait_for_url(lambda u: "rdId=" in u, timeout=10000)
                    except Exception:
                        pass
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except Exception:
                        pass
                    ctx["zones_base_url"] = page.url
        except Exception as e:
            print(f"{_ts()} [flow] zones: round-select skipped ({e})")

    # --- Open the popup ---
    popup_btn = await page.query_selector("button#popup-avail")
    if not popup_btn:
        await _manual_takeover(page, worker_id, notifier,
            "popup-avail button not found — open popup manually then press Enter")
        return "manual"

    # Dismiss any leftover fancybox overlay
    try:
        overlay = await page.query_selector(".fancybox-overlay")
        if overlay and await overlay.is_visible():
            print("[flow] Dismissing existing fancybox overlay")
            await page.keyboard.press("Escape")
            await page.wait_for_selector(".fancybox-overlay", state="hidden", timeout=3000)
    except Exception:
        pass

    popup_btn = await page.query_selector("button#popup-avail")
    if not popup_btn:
        await _manual_takeover(page, worker_id, notifier, "popup-avail disappeared after overlay dismiss")
        return "manual"

    loaded = False
    for attempt in range(1, 3):
        try:
            await popup_btn.click()
            await page.wait_for_selector("#popup-event-zone #avail_data", timeout=6000)
            loaded = True
            break
        except Exception as e:
            print(f"{_ts()} [flow] Popup open attempt {attempt}/2: {e}")
            popup_btn = await page.query_selector("button#popup-avail")
            if not popup_btn:
                break

    if not loaded:
        await _manual_takeover(page, worker_id, notifier,
            "Zone popup failed to load — open it manually then press Enter")
        return "manual"

    # --- Parse rows while popup is open ---
    rows = await page.query_selector_all("#avail_data tbody tr")
    zone_rows = []  # (zcode, seat_count, tr_element)
    for row in rows:
        onclick = await row.get_attribute("onclick") or ""
        m = _re.search(r"gonextstep\('([^']+)','(\w+)'", onclick)
        if not m:
            continue
        zcode = m.group(2)
        tds = await row.query_selector_all("td a")
        count = 0
        if tds:
            try:
                count = int((await tds[-1].inner_text()).strip())
            except ValueError:
                pass
        zone_rows.append((zcode, count, row))

    seat_map = {z: c for z, c, _ in zone_rows}
    print(f"{_ts()} [flow] Zone availability: {seat_map}")

    available = [(z, c, r) for z, c, r in zone_rows if c > 0 and z not in zones_tried]
    if not available:
        if all(c == 0 for _, c, _ in zone_rows):
            raise _SoldOut("All zones show 0 seats in popup table")
        await _manual_takeover(page, worker_id, notifier,
            f"All available zones already tried ({zones_tried}) — navigate manually then press Enter")
        ctx["zones_tried"] = set()
        return "manual"

    # Order by priority
    priority = concert.get("zone_priority") or []
    ordered_rows = []
    seen = set()
    for pref in priority:
        for z, c, r in available:
            if (z == pref or z.startswith(pref)) and z not in seen:
                ordered_rows.append((z, c, r))
                seen.add(z)
    for z, c, r in available:
        if z not in seen:
            ordered_rows.append((z, c, r))

    # Store zone order (code only) for fast-switching in _h_fixed
    ctx["zone_order"] = [(z, "fixed.php") for z, _, _ in ordered_rows]

    zcode, _, tr_el = ordered_rows[0]
    ctx["zone_current"] = zcode
    print(f"{_ts()} [flow] Clicking zone {zcode} row (seats={seat_map.get(zcode)}) via popup tr")

    # Fire tr click + gonextstep AJAX in parallel — server only processes one,
    # whichever wins. Wait for fixed.php URL only briefly here; the real wait
    # for seat-DOM happens in _select_seats which can start polling earlier
    # if dispatch loop hands off fast.
    try:
        await page.evaluate(
            f"""() => {{
                const tr = document.querySelector("#avail_data tbody tr[onclick*=\\"'{zcode}'\\"]");
                if (tr) tr.dispatchEvent(new MouseEvent('click', {{bubbles:true, cancelable:true}}));
                try {{ if (typeof gonextstep === 'function') gonextstep('fixed.php','{zcode}',new MouseEvent('click',{{bubbles:true}})); }} catch(e) {{}}
            }}"""
        )
        await page.wait_for_url(lambda u: "fixed.php" in u, timeout=18000)
        print(f"{_ts()} [flow] Reached fixed.php for zone {zcode}")
        return "ok"
    except Exception as e:
        print(f"{_ts()} [flow] Zone {zcode} click failed: {e}")
        zones_tried.add(zcode)
        return "ok"


async def _h_fixed(page, concert, ctx, worker_id, notifier, settings, debug):
    import re as _re

    await _debug_pause(page, worker_id, f"fixed.php zone={ctx.get('zone_current')}", debug)

    try:
        await _select_seats(page, concert)
        # _select_seats returns only after navigating away from fixed.php
        return "ok"

    except _SoldOut as so:
        zcode = ctx.get("zone_current")
        print(f"{_ts()} [flow] Zone {zcode} sold out/taken: {so}")
        notifier.send(f"Worker {worker_id}: zone {zcode} taken, trying next")
        if zcode:
            ctx.setdefault("zones_tried", set()).add(zcode)

        # Always go back to zones page — popup click is the only reliable navigation
        zones_url = ctx.get("zones_base_url", "")
        if zones_url:
            print(f"{_ts()} [flow] Zone {zcode} taken — back to zones.php for next zone")
            try:
                await page.goto(zones_url, wait_until="domcontentloaded", timeout=15000)
            except Exception as e:
                err = str(e)
                # Payment redirect interrupted our goto — that means confirm actually succeeded
                if "paymentall.php" in err or "paymentall.php" in page.url:
                    print(f"{_ts()} [flow] goto interrupted by payment redirect — confirm was successful")
                    return "ok"
                # ERR_ABORTED can also mean server redirected us to payment
                if "ERR_ABORTED" in err and "paymentall.php" in page.url:
                    print(f"{_ts()} [flow] ERR_ABORTED + on payment — confirm was successful")
                    return "ok"
                print(f"{_ts()} [flow] Back to zones.php failed: {e}")
                # If we ended up on payment anyway, dispatch loop will handle it
                if "paymentall.php" in page.url:
                    return "ok"
        else:
            await _manual_takeover(page, worker_id, notifier,
                "Zone sold out, no zones_base_url cached — navigate to zones page manually then press Enter")
            return "manual"
        return "ok"


async def _h_payment(page, concert, ctx, worker_id, notifier, settings, debug):
    msg = f"Worker {worker_id} reached PAYMENT page — complete payment in browser window {worker_id}"
    print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
    notifier.send(msg)
    print(f"{_ts()} [worker {worker_id}] Waiting for manual payment. Close browser window when done.")
    await asyncio.Event().wait()
    return _DONE


async def _h_verify_condition(page, concert, ctx, worker_id, notifier, settings, debug):
    """Handle verify_condition.php — round selector + confirm button.
    If page exposes #rdId dropdown, picks the round per concert['round_index']
    (1-based, default 1 = first real round, skipping placeholder).
    Without rdId selection, zones.php loads without rdId param and the seat
    popup never populates."""
    # --- Select round if dropdown present ---
    try:
        sel_el = await page.query_selector("select#rdId, select[name='rdId']")
        if sel_el:
            options = await page.evaluate(
                """() => {
                    const s = document.querySelector("select#rdId, select[name='rdId']");
                    if (!s) return [];
                    return [...s.options].map(o => ({value: o.value, text: o.text.trim()}));
                }"""
            )
            # Filter placeholders (empty value or text containing "select")
            real = [o for o in options if o["value"] and "select" not in o["text"].lower()]
            if real:
                idx = max(1, int(concert.get("round_index", 1))) - 1
                idx = min(idx, len(real) - 1)
                chosen = real[idx]
                print(f"{_ts()} [flow] verify_condition: selecting round '{chosen['text']}' (value={chosen['value']})")
                await page.select_option("select#rdId, select[name='rdId']", chosen["value"])
                await _random_delay(150, 400)
            else:
                print(f"{_ts()} [flow] verify_condition: #rdId present but no real options")
    except Exception as e:
        print(f"{_ts()} [flow] verify_condition: round-select skipped ({e})")

    # --- Tick T&C agreement (input#rdagree is a radio, not checkbox on TTM) ---
    try:
        await page.evaluate(
            """() => {
                const a = document.querySelector('#rdagree, input[name="rdagree"]');
                if (a) { a.checked = true; a.dispatchEvent(new Event('change', {bubbles:true})); }
                document.querySelectorAll('input[type=checkbox]').forEach(b => {
                    if (!b.checked && b.offsetParent !== null) {
                        b.checked = true;
                        b.dispatchEvent(new Event('change', {bubbles:true}));
                    }
                });
            }"""
        )
    except Exception:
        pass

    # Order matters: real confirm button first. a[href*='zones.php'] is the
    # breadcrumb link and must NEVER be matched here.
    confirm_selectors = [
        "button#btn_verify",
        "button.btn-solid-round5-blue[data-query]",
        "button.btn-red.btn-signin-confirm",
        "button.btn-red",
        "a.btn-red",
        "button[type='submit']",
        "input[type='submit']",
    ]
    for sel in confirm_selectors:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                print(f"{_ts()} [flow] verify_condition: clicking {sel}")
                await el.click()
                try:
                    await page.wait_for_url(
                        lambda u: "zones.php" in u or "fixed.php" in u,
                        timeout=10000,
                    )
                except Exception:
                    pass
                return "ok"
        except Exception:
            pass

    await _manual_takeover(page, worker_id, notifier,
        "verify_condition page: couldn't find confirm button — click it manually then press Enter")
    return "manual"


async def _h_error(page, concert, ctx, worker_id, notifier, settings, debug):
    """Handle error.php — log errcode, clear stale k/rdId, navigate back to zones."""
    import re as _re
    m = _re.search(r"errcode=(\d+)", page.url)
    errcode = m.group(1) if m else "?"
    print(f"{_ts()} [worker {worker_id}] error.php errcode={errcode} — navigating back to zones")
    notifier.send(f"Worker {worker_id}: error.php errcode={errcode}, retrying zones")

    # Clear cached k/rdId — fresh ones will be extracted from next zones visit
    ctx.pop("k_val", None)
    ctx.pop("rd_id", None)
    ctx.pop("booking_prefix", None)

    zones_url = ctx.get("zones_base_url", "")
    if zones_url:
        try:
            await page.goto(zones_url, wait_until="domcontentloaded", timeout=15000)
            return "ok"
        except Exception as e:
            print(f"{_ts()} [flow] goto zones_url failed: {e}")

    # Fallback: browser back
    try:
        await page.go_back(wait_until="domcontentloaded", timeout=10000)
    except Exception as e:
        print(f"{_ts()} [flow] go_back failed: {e}")
    return "ok"


async def _h_unknown(page, concert, ctx, worker_id, notifier, settings, debug):
    await _manual_takeover(page, worker_id, notifier,
        f"Unknown page: {page.url} — navigate to the correct page then press Enter")
    return "manual"


_HANDLERS = {
    "home":             _h_home,
    "login":            _h_login,
    "verify_condition": _h_verify_condition,
    "verify":           _h_verify,
    "queue":            _h_queue,
    "event":            _h_event,
    "zones":            _h_zones,
    "fixed":            _h_fixed,
    "payment":          _h_payment,
    "error":            _h_error,
    "unknown":          _h_unknown,
}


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

    override = settings.get("browser_override")
    browser_type_name = override or worker_spec.get("browser", "chromium")
    # "chrome" alias = chromium engine + chrome channel (system Chrome)
    use_chrome_channel = browser_type_name == "chrome"
    if use_chrome_channel:
        browser_type_name = "chromium"
    is_mobile = worker_spec.get("mobile", False)

    async with async_playwright() as p:
        browser_type = getattr(p, browser_type_name)
        headless = settings.get("headless", False)
        vp_w, vp_h = (390, 844) if is_mobile else (1280, 900)
        launch_kwargs = dict(
            user_data_dir=str(data_dir),
            headless=headless,
            no_viewport=True,
            proxy=proxy,
            locale="th-TH",
            timezone_id="Asia/Bangkok",
        )
        # channel only valid for chromium. firefox/webkit reject it.
        # default chromium uses system chrome (Akamai bypass works better).
        # explicit "chromium" override = bundled chromium, no channel.
        if browser_type_name == "chromium" and (use_chrome_channel or override is None):
            launch_kwargs["channel"] = "chrome"
        print(f"{_ts()} [worker {worker_id}] Launching {browser_type_name}"
              f"{' (chrome channel)' if launch_kwargs.get('channel') else ''}")
        context: BrowserContext = await browser_type.launch_persistent_context(**launch_kwargs)
        page = context.pages[0] if context.pages else await context.new_page()
        for extra in context.pages[1:]:
            try:
                await extra.close()
            except Exception:
                pass

        async def log_step(label: str):
            print(f"{_ts()} [worker {worker_id}] STEP: {label} | url={page.url} | title={await page.title()}")

        async def screenshot(label: str):
            shots_dir = Path("debug_screenshots")
            shots_dir.mkdir(exist_ok=True)
            safe = label.replace(' ', '_')
            path = shots_dir / f"worker{worker_id}_{safe}.png"
            html_path = shots_dir / f"worker{worker_id}_{safe}.html"
            try:
                await page.screenshot(path=str(path))
                html_path.write_text(await page.content())
            except Exception as e:
                print(f"{_ts()} [worker {worker_id}] Screenshot failed: {e}")
                return
            print(f"{_ts()} [worker {worker_id}] Screenshot: {path}  HTML: {html_path}")

        try:
            debug = settings.get("debug", False)
            base_url = settings.get("base_url", "https://www.thaiticketmajor.com")

            # Pre-loop: login check + sale time gate, then start dispatch from event page
            await log_step("pre-loop: login check")
            if not await _check_session(page, base_url, worker_id):
                print(f"{_ts()} [worker {worker_id}] Not logged in — running login flow")
                try:
                    await _login_if_needed(page, account, concert, worker_id, notifier, settings)
                except Exception as e:
                    print(f"{_ts()} [worker {worker_id}] Auto login failed: {e}")
                # Recheck loop: if user hits Enter without completing login,
                # re-prompt until session is valid. Avoids cascading errors mid-flow.
                while not await _check_session(page, base_url, worker_id):
                    await _manual_takeover(page, worker_id, notifier,
                        "Login required — sign in manually in browser then press Enter")

            await _wait_for_sale_time(page, concert, worker_id)

            # Navigate to event page to start dispatch loop
            await page.goto(concert["event_url"], wait_until="domcontentloaded", timeout=30000)
            await screenshot("start")

            # Shared state passed between page handlers
            ctx = {"account": account}
            visits: dict[str, int] = {}

            # Dispatch loop
            while True:
                kind = _classify_page(page.url)
                visits[kind] = visits.get(kind, 0) + 1

                # fixed.php is the hot path — skip all logging, screenshots, title
                # round-trips, logger injection. Every ms matters when racing for seats.
                if kind == "fixed":
                    print(f"{_ts()} [worker {worker_id}] Page type: fixed (visit #{visits[kind]}) — FAST PATH")
                    if visits[kind] > _MAX_VISITS.get(kind, 2):
                        await _manual_takeover(page, worker_id, notifier,
                            f"Stuck on 'fixed' page {visits[kind]} times — fix manually then press Enter")
                        visits[kind] = 0
                        continue
                    result = await _HANDLERS["fixed"](page, concert, ctx, worker_id, notifier, settings, debug)
                    # Logger + screenshot AFTER handler returns (page already navigated)
                    try:
                        await _inject_interaction_logger(page, worker_id, _classify_page(page.url))
                    except Exception:
                        pass
                    await screenshot("after_fixed")
                    if result is _DONE:
                        break
                    continue

                await log_step(f"dispatch url={page.url}")
                print(f"{_ts()} [worker {worker_id}] Page type: {kind} (visit #{visits[kind]})")

                if visits[kind] > _MAX_VISITS.get(kind, 2):
                    print(f"{_ts()} [worker {worker_id}] Stuck on {kind} x{visits[kind]} — manual takeover")
                    await _manual_takeover(page, worker_id, notifier,
                        f"Stuck on '{kind}' page {visits[kind]} times — fix manually then press Enter")
                    visits[kind] = 0
                    continue

                try:
                    await _inject_interaction_logger(page, worker_id, kind)
                except Exception:
                    pass

                handler = _HANDLERS[kind]
                result = await handler(page, concert, ctx, worker_id, notifier, settings, debug)

                # If handler landed us on fixed.php, skip screenshot — next iteration
                # is the fast path and we don't want to block on page.content() now.
                if "fixed.php" not in page.url:
                    await screenshot(f"after_{kind}")

                if result is _DONE:
                    break
                # "ok" or "manual" — re-classify after navigation

        except _DebugAbort as e:
            print(f"{_ts()} [worker {worker_id}] Aborted by user")
        except _SoldOut as e:
            print(f"{_ts()} [worker {worker_id}] SOLD OUT: {e}")
            await screenshot("sold_out")
        except Exception as e:
            print(f"{_ts()} [worker {worker_id}] Error: {e}")
            await screenshot("error")
            await _debug_pause(page, worker_id, "error — inspect page", settings.get("debug", False))
        finally:
            if settings.get("debug", False):
                print(f"{_ts()} [worker {worker_id}] Debug mode — browser stays open. Ctrl+C to quit.")
                try:
                    await asyncio.Event().wait()
                except Exception:
                    pass
            await context.close()


async def _login_if_needed(page: Page, account: dict, concert: dict, worker_id: int, notifier: Notifier, settings: dict):
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")
    # Check login status on homepage (avoids triggering Akamai on signin page)
    await page.goto(f"{base_url}/index.html", wait_until="domcontentloaded", timeout=30000)
    try:
        await page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass  # TTM keeps beacons open — networkidle rarely reaches
    await _check_akamai_challenge(page, worker_id, notifier)
    print(f"{_ts()} [worker {worker_id}] Login check on URL: {page.url}")
    try:
        await page.wait_for_selector("#div_signout, a[href*='/user/myticket.php'], a[href*='logout.php']", timeout=8000)
        print(f"{_ts()} [worker {worker_id}] Already logged in via saved session")
        return
    except Exception:
        cookies = await page.context.cookies()
        print(f"{_ts()} [worker {worker_id}] Login check failed. Cookies: {len(cookies)}. Will run login flow.")
        pass

    for attempt in range(3):
        try:
            await page.goto(f"{base_url}/user/signin.php", wait_until="domcontentloaded", timeout=45000)
            break
        except Exception as e:
            print(f"{_ts()} [worker {worker_id}] signin goto attempt {attempt+1} failed: {e}. Waiting for Akamai challenge...")
            await asyncio.sleep(5)
    # Diagnose signin page: enumerate inputs/buttons so real selectors can be derived.
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=10000)
        await asyncio.sleep(2)
        diag = await page.evaluate("""() => {
            const inputs = [...document.querySelectorAll('input')].map(e => ({
                type: e.type, name: e.name, id: e.id, cls: e.className, placeholder: e.placeholder
            }));
            const btns = [...document.querySelectorAll('button, a.btn, input[type=submit]')].map(e => ({
                tag: e.tagName, type: e.type, id: e.id, cls: e.className, text: (e.innerText||e.value||'').trim().slice(0,40)
            }));
            return { url: location.href, inputs, btns };
        }""")
        print(f"{_ts()} [worker {worker_id}] SIGNIN DIAG: url={diag['url']}")
        for i in diag['inputs']:
            print(f"  INPUT type={i['type']} name={i['name']} id={i['id']} cls={i['cls']} placeholder={i['placeholder']}")
        for b in diag['btns']:
            print(f"  BTN {b['tag']} type={b['type']} id={b['id']} cls={b['cls']} text='{b['text']}'")
        # dump HTML for analysis
        shots = Path("debug_screenshots"); shots.mkdir(exist_ok=True)
        (shots / f"worker{worker_id}_signin.html").write_text(await page.content())
        print(f"{_ts()} [worker {worker_id}] SIGNIN HTML dumped: debug_screenshots/worker{worker_id}_signin.html")
    except Exception as e:
        print(f"{_ts()} [worker {worker_id}] SIGNIN DIAG failed: {e}")

    # Listen for 403 on form submit so we surface Akamai blocks instead of timing out silently.
    blocked = {"v": False}
    def _on_resp(resp):
        if "/user/" in resp.url and resp.status >= 400:
            blocked["v"] = True
            print(f"{_ts()} [worker {worker_id}] BLOCKED resp: {resp.status} {resp.url}")
    page.on("response", _on_resp)

    try:
        form = page.locator("form#frm-signin-page")
        await form.wait_for(state="attached", timeout=30000)
        await page.wait_for_function("() => { const t = document.querySelector('form#frm-signin-page input[name=\"ttk\"]'); return t && t.value.length > 0; }", timeout=10000)
        await form.locator("input[name='username']").fill(account["email"])
        await _random_delay(100, 300)
        await form.locator("input[name='password']").fill(account["password"])
        await _random_delay(300, 600)
        await form.locator("button.btn-red.btn-signin").click()
        try:
            await page.wait_for_url(lambda u: "/user/signin.php" not in u, timeout=20000)
        except Exception:
            print(f"{_ts()} [worker {worker_id}] Login click submitted but URL still on signin")
        try:
            await page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        await _check_akamai_challenge(page, worker_id, notifier)
        if blocked["v"]:
            msg = f"Worker {worker_id}: Akamai 403 on login. Cooldown 30-60min, OR log in manually when bot pauses."
            print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
            try: notifier.send(msg)
            except Exception: pass
            raise RuntimeError("Akamai 403 — login blocked")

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

        print(f"{_ts()} [worker {worker_id}] Logged in as {account['email']}")
    except Exception as e:
        print(f"{_ts()} [worker {worker_id}] Login failed: {e}")
