"""fixed.php — seat picking and confirmation.

JS runs in-browser so the full pick+click sequence fires without Python
round-trips. Retries within zone on mid-session races.
"""
from __future__ import annotations

import asyncio
import time

from patchright.async_api import Page

from bot.debug_tools import manual_takeover
from bot.logger import ts, log_event
from bot.pages.zones import SoldOut

# ---------------------------------------------------------------------------
# Seat-pick + confirm JS
# ---------------------------------------------------------------------------
# Algorithm summary:
# 1. Find all .seatuncheck divs.
# 2. Parse row labels + col numbers from data-seat="Label-N".
# 3. Row order: prefer_rows first, then center-out by row index.
# 4. For each row, find the contiguous run of `want` seats closest to midCol.
# 5. Fire full mousedown/mouseup/click sequence (TTM binds to mousedown).
# 6. Click #booknow / #bookmnow confirm button.
# Jitter ≤500ms total for up to 4 seats.

_JS_PICK_AND_CLICK = """
async (params) => {
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    const { want, strategy } = params;

    const available = Array.from(document.querySelectorAll("div[id^='checkseat-'].seatuncheck"));
    if (!available.length) return null;

    // Uncheck stale seats from a previous attempt
    document.querySelectorAll("div[id^='checkseat-'].seatchecked").forEach(el => el.click());

    // Parse seat coords from data-seat="RowLabel-ColNum"
    const seats = [];
    for (const el of available) {
        const parts = (el.getAttribute('data-seat') || '').split('-');
        if (parts.length >= 2 && /^\\d+$/.test(parts[1]))
            seats.push({ id: el.id, rowLabel: parts[0], col: parseInt(parts[1]) });
    }
    if (!seats.length) return { status: 'no_seats' };

    // Map row labels → numeric index (alphabetical order = natural row order)
    const rowLabels = [...new Set(seats.map(s => s.rowLabel))].sort();
    const labelToIdx = Object.fromEntries(rowLabels.map((lbl, i) => [lbl, i + 1]));
    const seatsIdx = seats.map(s => ({ ...s, row: labelToIdx[s.rowLabel] }));

    const totalCols = Math.max(...seatsIdx.map(s => s.col));
    const midCol = totalCols / 2.0;

    const avoidSet = new Set(strategy.avoid_rows || []);
    const filtered = seatsIdx.filter(s => !avoidSet.has(s.rowLabel) && !avoidSet.has(s.row));
    if (!filtered.length) return { status: 'no_seats' };

    const byRow = {};
    for (const s of filtered) (byRow[s.row] = byRow[s.row] || []).push(s);
    const allRows = Object.keys(byRow).map(Number).sort((a, b) => a - b);
    const midRow = (allRows[0] + allRows[allRows.length - 1]) / 2.0;

    const preferSet = new Set(strategy.prefer_rows || []);
    const preferCenter = strategy.prefer_center !== false;
    const priorityRows = allRows.filter(r => preferSet.has(r) || preferSet.has(rowLabels[r - 1]));
    const prioritySet = new Set(priorityRows);
    let extraRows = allRows.filter(r => !prioritySet.has(r));
    if (preferCenter) extraRows.sort((a, b) => Math.abs(a - midRow) - Math.abs(b - midRow));
    const rowOrder = [...priorityRows, ...extraRows];

    const target = Math.min(want, filtered.length);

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

    // Phase 1: try a full adjacent block of `target` seats in any row (best case)
    let picks = null;
    for (const row of rowOrder) {
        picks = bestRun(byRow[row], target);
        if (picks) break;
    }

    // Phase 2: no full adjacent block — seed with largest adjacent run, then fill
    // with nearest individual seats until we reach exactly `target`.
    if (!picks) {
        let seed = null;
        for (const row of rowOrder) {
            for (let cnt = target - 1; cnt >= 1; cnt--) {
                seed = bestRun(byRow[row], cnt);
                if (seed) break;
            }
            if (seed) break;
        }
        if (seed) {
            const pickedIds = new Set(seed.map(s => s.id));
            const seedCenterCol = (seed[0].col + seed[seed.length - 1].col) / 2.0;
            const seedRow = seed[0].row;
            // Pool: all filtered seats not yet picked, sorted by proximity to seed
            const pool = filtered
                .filter(s => !pickedIds.has(s.id))
                .sort((a, b) => {
                    const da = Math.abs(a.row - seedRow) * 1000 + Math.abs(a.col - seedCenterCol);
                    const db = Math.abs(b.row - seedRow) * 1000 + Math.abs(b.col - seedCenterCol);
                    return da - db;
                });
            picks = [...seed];
            for (const s of pool) {
                if (picks.length >= target) break;
                picks.push(s);
            }
        } else {
            // No run of any length — grab individual seats closest to midCol
            picks = filtered
                .sort((a, b) => Math.abs(a.col - midCol) - Math.abs(b.col - midCol))
                .slice(0, target);
        }
    }
    if (!picks || !picks.length) return { status: 'no_picks' };

    try {
        // TTM binds seat-toggle to mousedown — fire full event sequence.
        // native el.click() flips CSS class but doesn't register server-side.
        // Jitter: 10-25ms between mouse events, 20-40ms between seats.
        // 4 seats ≈ 320ms total — within 500ms cap.
        const jitter = (a, b) => a + Math.random() * (b - a);
        const fireClickSequence = async (el) => {
            if (!el) return false;
            const opts = { bubbles: true, cancelable: true, view: window, button: 0 };
            el.dispatchEvent(new MouseEvent('mousedown', opts));
            await sleep(jitter(10, 25));
            el.dispatchEvent(new MouseEvent('mouseup', opts));
            await sleep(jitter(5, 15));
            el.dispatchEvent(new MouseEvent('click', opts));
            return true;
        };

        for (const p of picks) {
            await fireClickSequence(document.getElementById(p.id));
            await sleep(jitter(20, 40));
        }
        window.__ttm_picked = picks.map(p => p.id);

        // Confirm — visible button differs on desktop vs mobile layout
        const btns = [
            document.querySelector('a#booknow'),
            document.querySelector('a#bookmnow'),
        ].filter(Boolean);
        if (!btns.length) return { status: 'no_confirm_btn' };
        const visible = btns.find(b => b.offsetParent !== null) || btns[0];
        await fireClickSequence(visible);
        window.__ttm_confirmed_at = Date.now();

        return {
            status: 'confirmed',
            picks: picks.map(p => ({ id: p.id, row: p.rowLabel, col: p.col })),
        };
    } catch (e) {
        return { status: 'js_error', error: e.message, stack: (e.stack || '').slice(0, 400) };
    }
}
"""


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------

async def handle_fixed(page, concert, ctx, worker_id, notifier, settings, debug):
    try:
        picks = await select_seats(page, concert, worker_id=worker_id, pause=ctx.get("pause"), debug=debug)
        if picks:
            ctx["seats_secured"] = picks
        return "ok"
    except SoldOut as so:
        return await _on_zone_sold_out(page, concert, ctx, worker_id, notifier, so)


async def _on_zone_sold_out(page, concert, ctx, worker_id, notifier, exc) -> str:
    zcode = ctx.get("zone_current")
    print(f"{ts()} [flow] Zone {zcode} sold out/taken: {exc}")
    print(f"{ts()} [flow] Zone {zcode} taken — trying next")
    if zcode:
        ctx.setdefault("zones_tried", set()).add(zcode)

    zones_url = ctx.get("zones_base_url", "")
    if not zones_url:
        await manual_takeover(page, worker_id, notifier,
            "Zone sold out, no zones_base_url cached — navigate to zones page manually then press Enter")
        return "manual"

    print(f"{ts()} [flow] Zone {zcode} taken — back to zones.php for next zone")
    try:
        await page.goto(zones_url, wait_until="domcontentloaded", timeout=15000)
    except Exception as e:
        err = str(e)
        if "paymentall.php" in err or "paymentall.php" in page.url:
            print(f"{ts()} [flow] goto interrupted by payment redirect — confirm was successful")
            return "ok"
        if "ERR_ABORTED" in err and "paymentall.php" in page.url:
            print(f"{ts()} [flow] ERR_ABORTED + on payment — confirm was successful")
            return "ok"
        print(f"{ts()} [flow] Back to zones.php failed: {e}")
        if "paymentall.php" in page.url:
            return "ok"
    return "ok"


# ---------------------------------------------------------------------------
# Core seat-selection logic
# ---------------------------------------------------------------------------

async def select_seats(
    page: Page,
    concert: dict,
    worker_id: int = 0,
    pause=None,
    debug: bool = False,
) -> None:
    """Pick seats and confirm. Retries within zone on mid-session races.
    Raises SoldOut only when the zone is truly exhausted."""
    if "fixed.php" not in page.url:
        print(f"{ts()} [flow] Skipping seat select — not on fixed.php ({page.url})")
        return

    _attach_browser_console(page, debug=debug)

    want = concert["ticket_count"]
    params = {"want": want, "strategy": concert["seat_strategy"]}
    max_retries = concert.get("seat_retry_limit", 7)

    # Redirect-race: response listener catches paymentall 302 before URL update.
    # Saves ~50-200ms vs wait_for_url polling.
    redirect_event = asyncio.Event()

    def _on_response(resp):
        try:
            url = resp.url
            if (
                ("paymentall.php" in url or "/checkout" in url.lower())
                and resp.request.is_navigation_request()
            ):
                redirect_event.set()
        except Exception:
            pass

    def _on_framenav(frame):
        try:
            if frame is page.main_frame and "fixed.php" not in frame.url:
                redirect_event.set()
        except Exception:
            pass

    page.on("response", _on_response)
    page.on("framenavigated", _on_framenav)

    try:
        for attempt in range(1, max_retries + 1):
            # Anytime manual pause — 'm' in terminal blocks here until c/r/q/Enter.
            # Returns None instantly when no pause active (hot path: zero cost).
            # On pause: always hand off to dispatch loop — it re-classifies page.url
            # correctly whether user stayed on fixed.php or navigated elsewhere.
            if pause is not None and await pause.checkpoint(page, worker_id, None, f"seat attempt {attempt}"):
                print(f"{ts()} [flow] Resuming from manual pause — handing off to dispatch loop")
                return

            await _wait_for_seat_dom(page, worker_id)

            result = await _run_pick_js(page, params, worker_id)
            status = result.get("status") if isinstance(result, dict) else "unknown"

            if status in ("no_seats", "no_picks"):
                raise SoldOut(f"Seat picker: {status}")
            if status == "no_confirm_btn":
                raise SoldOut("confirm button not found — zone may be sold out")
            if status == "js_error":
                print(f"{ts()} [flow] Picker JS error: {result.get('error')} stack={result.get('stack')}")
                raise SoldOut(f"Picker JS error: {result.get('error')}")
            if status != "confirmed":
                print(f"{ts()} [flow] Unexpected picker result: {result}")

            picks = result.get("picks", []) if isinstance(result, dict) else []
            print(f"{ts()} [flow] Seats picked (attempt {attempt}): {[(p['row'], p['col']) for p in picks]}")
            log_event(worker_id, "seat_picked", count=len(picks), attempt=attempt)

            redirected = await _wait_for_redirect(page, redirect_event)
            if redirected:
                print(f"{ts()} [flow] Confirm success — navigated to {page.url}")
                log_event(worker_id, "payment_redirect", url=page.url)
                return picks

            # Check for TTM error popup before next attempt
            popup_info = await _check_error_popup(page)
            if popup_info:
                print(f"{ts()} [flow] Error popup (attempt {attempt}): {popup_info.get('msg')}")
                log_event(worker_id, "seat_popup", msg=popup_info.get("msg"), exrole=popup_info.get("exrole"), attempt=attempt)
                await _dismiss_error_popup(page, popup_info, worker_id)
            else:
                print(f"{ts()} [flow] Still on fixed.php (attempt {attempt}) — seats taken, re-picking")

            redirect_event.clear()

        raise SoldOut(f"Zone: couldn't secure seats after {max_retries} intra-zone retries")
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:
            pass
        try:
            page.remove_listener("framenavigated", _on_framenav)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _attach_browser_console(page: Page, debug: bool = False) -> None:
    if getattr(page, "_ttm_console_attached", False):
        return
    # console.error is suppressed outside debug — dominated by CSP noise from TTM's own scripts
    page.on("console", lambda m: (
        print(f"{ts()} [browser console.{m.type}] {m.text}")
        if (m.type != "error" or debug) else None
    ))
    page.on("pageerror", lambda exc: print(f"{ts()} [browser pageerror] {exc}"))
    page.on("dialog", lambda d: (
        print(f"{ts()} [browser dialog] type={d.type} msg={d.message}")
        or asyncio.create_task(d.dismiss())
    ))
    page._ttm_console_attached = True


async def _wait_for_seat_dom(page: Page, worker_id: int) -> None:
    """Poll at 50ms until at least one .seatuncheck appears. Raises SoldOut on timeout."""
    t0 = time.time()
    print(f"{ts()} [flow] Polling for seat DOM...")
    try:
        await page.wait_for_function(
            "() => document.querySelectorAll(\"div[id^='checkseat-'].seatuncheck\").length > 0",
            timeout=15000,
            polling=50,
        )
        print(f"{ts()} [flow] Seat DOM appeared after {time.time() - t0:.2f}s")
    except Exception as e:
        if "fixed.php" not in page.url:
            print(f"{ts()} [flow] Page navigated mid-wait — likely success: {page.url}")
            return
        try:
            diag = await page.evaluate("""() => {
                const uncheck = document.querySelectorAll("div[id^='checkseat-'].seatuncheck").length;
                const checked = document.querySelectorAll("div[id^='checkseat-'].seatchecked").length;
                const all    = document.querySelectorAll("div[id^='checkseat-']").length;
                return { url: location.href, uncheck, checked, all };
            }""")
            print(f"{ts()} [flow] seat-wait timeout diag: {diag}")
        except Exception:
            pass
        raise SoldOut(f"No available seats on fixed.php: {e}")


async def _run_pick_js(page: Page, params: dict, worker_id: int) -> dict:
    """Run the in-browser pick+click JS. Returns result dict."""
    try:
        return await page.evaluate(_JS_PICK_AND_CLICK, params)
    except Exception as e:
        if "fixed.php" not in page.url:
            print(f"{ts()} [flow] evaluate interrupted — page navigated to {page.url}")
            return {"status": "navigated"}
        print(f"{ts()} [flow] evaluate failed: {e}")
        raise SoldOut(f"Pick evaluate failed: {e}")


async def _check_error_popup(page: Page) -> dict | None:
    """Return popup info dict if the TTM error popup is visible, else None."""
    try:
        return await page.evaluate("""() => {
            const box = document.querySelector('#popup_alert');
            const visible = box && box.offsetParent !== null;
            if (!visible) return null;
            const msg = (document.querySelector('#alertmessage')?.innerText || '').trim();
            const exrole = document.querySelector('#exrole')?.value || '';
            return { msg, exrole };
        }""")
    except Exception:
        return None


async def _dismiss_error_popup(page: Page, info: dict, worker_id: int) -> None:
    """Close the TTM error popup and reload the page if exrole=reload."""
    try:
        dismissed = await page.evaluate("""() => {
            if (typeof MessageClose === 'function') { MessageClose(); return true; }
            const btn = document.querySelector('#popup_alert .btn-red');
            if (btn) { btn.click(); return true; }
            return false;
        }""")
        if dismissed:
            print(f"{ts()} [flow] Error popup dismissed (exrole={info.get('exrole')})")
        else:
            print(f"{ts()} [flow] Could not close error popup — MessageClose() and .btn-red both missing")
    except Exception as e:
        print(f"{ts()} [flow] Error popup dismiss failed: {e}")

    if info.get("exrole") == "reload":
        try:
            await page.reload(wait_until="domcontentloaded", timeout=15000)
            print(f"{ts()} [flow] Reloaded fixed.php after popup (exrole=reload)")
        except Exception as e:
            if "fixed.php" not in page.url:
                print(f"{ts()} [flow] Reload navigated away to {page.url} — likely success")
            else:
                print(f"{ts()} [flow] Page reload failed: {e}")


async def _wait_for_redirect(page: Page, redirect_event: asyncio.Event) -> bool:
    """Race redirect_event against wait_for_url. Returns True if redirected."""
    wait_url_task = asyncio.create_task(
        page.wait_for_url(lambda u: "fixed.php" not in u, timeout=10000)
    )
    event_task = asyncio.create_task(redirect_event.wait())
    done, pending = await asyncio.wait(
        {wait_url_task, event_task},
        return_when=asyncio.FIRST_COMPLETED,
    )
    for t in pending:
        t.cancel()
    redirected = redirect_event.is_set() or "fixed.php" not in page.url
    if wait_url_task in done and not redirected:
        try:
            wait_url_task.result()
        except Exception:
            pass
    return redirected
