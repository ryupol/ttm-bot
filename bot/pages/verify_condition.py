"""verify_condition.php — round selector + T&C confirm."""
from __future__ import annotations

from patchright.async_api import Page

from bot.debug_tools import manual_takeover
from bot.logger import ts


async def handle_verify_condition(page, concert, ctx, worker_id, notifier, settings, debug):
    await do_verify_condition(page, concert, worker_id, notifier)
    return "ok"


async def do_verify_condition(
    page: Page,
    concert: dict,
    worker_id: int,
    notifier,
) -> None:
    """Select round (if #rdId dropdown present) and click the confirm button."""
    await _select_round(page, concert, worker_id, notifier)
    await _tick_terms(page)
    await _click_confirm(page, concert, worker_id, notifier)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

async def _select_round(page: Page, concert: dict, worker_id: int, notifier) -> None:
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
            print(f"{ts()} [flow] verify_condition: #rdId present but no real options")
            return

        idx = max(1, int(concert.get("round_index", 1))) - 1
        idx = min(idx, len(real) - 1)
        chosen = real[idx]
        print(f"{ts()} [flow] verify_condition: selecting round '{chosen['text']}' (value={chosen['value']})")
        await page.select_option("select#rdId, select[name='rdId']", chosen["value"])

        import asyncio as _asyncio, random as _random
        await _asyncio.sleep(_random.randint(150, 400) / 1000)

        # Sanity-check displayed selection
        try:
            actual_text = await page.evaluate(
                """() => {
                    const s = document.querySelector("select#rdId, select[name='rdId']");
                    if (!s) return '';
                    return (s.options[s.selectedIndex] || {}).text || '';
                }"""
            )
            if actual_text and actual_text.strip() != chosen["text"]:
                msg = (
                    f"Worker {worker_id}: round MISMATCH on verify_condition — "
                    f"expected '{chosen['text']}' got '{actual_text.strip()}'"
                )
                print(f"{ts()} [flow] WARN: {msg}")
        except Exception:
            pass
    except Exception as e:
        print(f"{ts()} [flow] verify_condition: round-select skipped ({e})")


async def _tick_terms(page: Page) -> None:
    """Tick T&C agreement checkbox / radio."""
    try:
        await page.evaluate(
            """() => {
                const a = document.querySelector('#rdagree, input[name="rdagree"]');
                if (a) {
                    a.checked = true;
                    a.dispatchEvent(new Event('change', {bubbles: true}));
                }
                document.querySelectorAll('input[type=checkbox]').forEach(b => {
                    if (!b.checked && b.offsetParent !== null) {
                        b.checked = true;
                        b.dispatchEvent(new Event('change', {bubbles: true}));
                    }
                });
            }"""
        )
    except Exception:
        pass


async def _click_confirm(page: Page, concert: dict, worker_id: int, notifier) -> None:
    # Real confirm button first. a[href*='zones.php'] is a breadcrumb — NEVER match it.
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
                print(f"{ts()} [flow] verify_condition: clicking {sel}")
                await el.click()
                try:
                    await page.wait_for_url(
                        lambda u: "zones.php" in u or "fixed.php" in u,
                        timeout=10000,
                    )
                except Exception:
                    pass
                return
        except Exception:
            pass

    await manual_takeover(page, worker_id, notifier,
        "verify_condition page: couldn't find confirm button — click it manually then press Enter")
