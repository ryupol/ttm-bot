"""Event page: find and click the offline buy button."""
from __future__ import annotations

from typing import Optional

from patchright.async_api import Page

from bot.logger import ts


async def find_offline_buy_button(page: Page, exclude_venues: list[str]) -> Optional[str]:
    """Return CSS selector for the clickable offline buy button, or None.

    Tries scoped lookup per .event-detail-item (skips live/rerun venues),
    then heuristic fallbacks against common TTM markup patterns.
    """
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
                print(f"{ts()} [flow] Heuristic match: {sel}")
                return sel
        except Exception:
            pass
    return None


async def click_buy_button(page: Page, selector: str, worker_id: int) -> bool:
    """Click the buy button with retries. Returns True if clicked."""
    import asyncio as _asyncio
    import random as _random

    for attempt in range(1, 4):
        try:
            await page.wait_for_selector(selector, timeout=3000)
            await _asyncio.sleep(_random.randint(50, 200) / 1000)
            await page.click(selector)
            print(f"{ts()} [flow] Buy button clicked (attempt {attempt})")
            return True
        except Exception as e:
            print(f"{ts()} [flow] Buy button click attempt {attempt}/3 failed: {e}")

    print(f"{ts()} [worker {worker_id}] CLICK FAIL — selector={selector!r} after 3 retries")
    return False
