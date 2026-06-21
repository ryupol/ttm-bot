"""zones.php — zone availability popup, round selection, zone click."""
from __future__ import annotations

import re

from patchright.async_api import Page

from bot.debug_tools import manual_takeover
from bot.logger import ts, log_event

# Sentinel imported in handler registration
_SOLD_OUT_CLASS = None  # resolved lazily to avoid circular import


class SoldOut(Exception):
    pass


async def handle_zones(page, concert, ctx, worker_id, notifier, settings, debug):
    await do_zones(page, concert, ctx, worker_id, notifier)
    return "ok"


async def do_zones(
    page: Page,
    concert: dict,
    ctx: dict,
    worker_id: int,
    notifier,
) -> None:
    zones_tried: set = ctx.setdefault("zones_tried", set())
    ctx["zones_base_url"] = page.url

    await _ensure_round_selected(page, concert, worker_id, ctx)

    # Open zone availability popup
    popup_btn = await page.query_selector("button#popup-avail")
    if not popup_btn:
        await manual_takeover(page, worker_id, notifier,
            "popup-avail button not found — open popup manually then press Enter")
        return

    await _dismiss_fancybox(page)

    popup_btn = await page.query_selector("button#popup-avail")
    if not popup_btn:
        await manual_takeover(page, worker_id, notifier,
            "popup-avail disappeared after overlay dismiss")
        return

    loaded = await _open_popup(page, popup_btn, worker_id, notifier)
    if not loaded:
        return

    zone_rows = await _parse_zone_rows(page)  # list of (zcode, count, tr_element)
    seat_map = {z: c for z, c, _ in zone_rows}
    print(f"{ts()} [flow] Zone availability ({len(zone_rows)} rows): {seat_map}")
    log_event(worker_id, "zone_popup", rows=len(zone_rows), avail=sum(1 for _, c, _ in zone_rows if c > 0))

    if not zone_rows:
        raise SoldOut("Zone popup parsed 0 rows — sold out or markup changed")

    available = [(z, c, r) for z, c, r in zone_rows if c > 0 and z not in zones_tried]
    if not available:
        if all(c == 0 for _, c, _ in zone_rows):
            raise SoldOut("All zones show 0 seats in popup table")
        await manual_takeover(page, worker_id, notifier,
            f"All available zones already tried ({zones_tried}) — navigate manually then press Enter")
        ctx["zones_tried"] = set()
        return

    ordered = _order_by_priority(available, concert.get("zone_priority") or [])
    ctx["zone_order"] = [(z, "fixed.php") for z, _, _ in ordered]

    zcode, _, _ = ordered[0]
    ctx["zone_current"] = zcode
    print(f"{ts()} [flow] Clicking zone {zcode} (seats={seat_map.get(zcode)}) via popup tr")

    try:
        # Fire tr click + gonextstep AJAX in parallel; server processes whichever wins.
        # Real seat-DOM wait happens in select_seats; we just need to reach fixed.php.
        await page.evaluate(
            f"""() => {{
                const tr = document.querySelector("#avail_data tbody tr[onclick*=\\"'{zcode}'\\"]");
                if (tr) tr.dispatchEvent(new MouseEvent('click', {{bubbles:true, cancelable:true}}));
                try {{
                    if (typeof gonextstep === 'function')
                        gonextstep('fixed.php', '{zcode}', new MouseEvent('click', {{bubbles:true}}));
                }} catch(e) {{}}
            }}"""
        )
        await page.wait_for_url(lambda u: "fixed.php" in u, timeout=18000)
        print(f"{ts()} [flow] Reached fixed.php for zone {zcode}")
        log_event(worker_id, "zone_picked", zone=zcode, seats=seat_map.get(zcode))
    except Exception as e:
        print(f"{ts()} [flow] Zone {zcode} click failed: {e}")
        zones_tried.add(zcode)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _ensure_round_selected(page: Page, concert: dict, worker_id: int, ctx: dict) -> None:
    """Select round via #rdId dropdown if URL is missing rdId param."""
    if "rdId=" in page.url:
        return
    try:
        sel_el = await page.query_selector("select#rdId, select[name='rdId']")
        if not sel_el:
            return
        options = await page.evaluate(
            """() => {
                const s = document.querySelector("select#rdId, select[name='rdId']");
                if (!s) return [];
                return [...s.options].map(o => ({value: o.value, text: o.text.trim()}));
            }"""
        )
        real = [o for o in options if o["value"] and "select" not in o["text"].lower()]
        if not real:
            return
        idx = min(max(1, int(concert.get("round_index", 1))) - 1, len(real) - 1)
        chosen = real[idx]
        print(f"{ts()} [flow] zones: selecting round '{chosen['text']}' (value={chosen['value']})")
        await page.select_option("select#rdId, select[name='rdId']", chosen["value"])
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
        print(f"{ts()} [flow] zones: round-select skipped ({e})")


async def _dismiss_fancybox(page: Page) -> None:
    try:
        overlay = await page.query_selector(".fancybox-overlay")
        if overlay and await overlay.is_visible():
            print("[flow] Dismissing existing fancybox overlay")
            await page.keyboard.press("Escape")
            await page.wait_for_selector(".fancybox-overlay", state="hidden", timeout=3000)
    except Exception:
        pass


async def _open_popup(page: Page, popup_btn, worker_id: int, notifier) -> bool:
    """Click popup button and wait for avail_data table. Returns True if loaded."""
    try:
        already = await page.evaluate(
            "() => !!document.querySelector('#popup-event-zone #avail_data tbody tr')"
        )
    except Exception:
        already = False

    if already:
        print(f"{ts()} [flow] Zone popup already open — re-querying in place")
        return True

    for attempt in range(1, 3):
        try:
            await popup_btn.click()
            await page.wait_for_selector("#popup-event-zone #avail_data", timeout=6000)
            return True
        except Exception as e:
            print(f"{ts()} [flow] Popup open attempt {attempt}/2: {e}")
            popup_btn = await page.query_selector("button#popup-avail")
            if not popup_btn:
                break

    await manual_takeover(page, worker_id, notifier,
        "Zone popup failed to load — open it manually then press Enter")
    return False


async def _parse_zone_rows(page: Page) -> list[tuple]:
    """Return list of (zcode, seat_count, tr_element) from the popup table."""
    rows = await page.query_selector_all("#avail_data tbody tr")
    result = []
    for row in rows:
        onclick = await row.get_attribute("onclick") or ""
        m = re.search(r"gonextstep\('([^']+)','(\w+)'", onclick)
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
        result.append((zcode, count, row))
    return result


def _order_by_priority(
    available: list[tuple],
    priority: list[str],
) -> list[tuple]:
    """Sort available zones: priority-matching first (prefix match), then rest."""
    ordered, seen = [], set()
    for pref in priority:
        for z, c, r in available:
            if (z == pref or z.startswith(pref)) and z not in seen:
                ordered.append((z, c, r))
                seen.add(z)
    for z, c, r in available:
        if z not in seen:
            ordered.append((z, c, r))
    return ordered
