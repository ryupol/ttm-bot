#!/usr/bin/env python3
"""
Pre-warm a worker's bot_data session by browsing TTM organically before sale day.
Goal: age the Akamai _abck cookie + add benign-looking traffic to the session
so the actual sale-day request burst doesn't look like a cold-start bot.

Usage:
    python3 scripts/prewarm_session.py --worker 1
    python3 scripts/prewarm_session.py --worker 2 --concert-list \
        https://www.thaiticketmajor.com/concert/foo.html,https://www.thaiticketmajor.com/concert/bar.html

Run 1+ hours before the sale.
"""
import argparse
import asyncio
import random
import sys
from pathlib import Path

# Make repo root importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from patchright.async_api import async_playwright  # noqa: E402


DEFAULT_CONCERTS = [
    "https://www.thaiticketmajor.com/index.html",
    "https://www.thaiticketmajor.com/concert/",
]


async def _idle(page, secs: float):
    """Random scroll + read time."""
    end = asyncio.get_event_loop().time() + secs
    while asyncio.get_event_loop().time() < end:
        try:
            await page.mouse.wheel(0, random.randint(200, 600))
        except Exception:
            pass
        await asyncio.sleep(random.uniform(2.0, 5.0))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", type=int, required=True, help="worker id (selects bot_data/worker_N/)")
    ap.add_argument(
        "--concert-list",
        default=",".join(DEFAULT_CONCERTS),
        help="comma-separated concert URLs to browse",
    )
    ap.add_argument("--idle-each", type=float, default=30.0, help="seconds to idle on each page")
    ap.add_argument("--headed", action="store_true", help="show browser (default headed for human-like signal)")
    args = ap.parse_args()

    urls = [u.strip() for u in args.concert_list.split(",") if u.strip()]
    if not urls:
        urls = DEFAULT_CONCERTS

    data_dir = Path(f"bot_data/worker_{args.worker}")
    data_dir.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(data_dir),
            headless=False,
            no_viewport=True,
            locale="th-TH",
            timezone_id="Asia/Bangkok",
            channel="chrome",
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        try:
            print(f"[prewarm] homepage")
            await page.goto("https://www.thaiticketmajor.com/index.html", wait_until="domcontentloaded", timeout=30000)
            await _idle(page, args.idle_each)

            random.shuffle(urls)
            for u in urls[:2]:
                print(f"[prewarm] {u}")
                try:
                    await page.goto(u, wait_until="domcontentloaded", timeout=30000)
                except Exception as e:
                    print(f"[prewarm] goto {u} failed: {e}")
                    continue
                await _idle(page, args.idle_each)

            print(f"[prewarm] done — bot_data/worker_{args.worker}/ aged ~{args.idle_each*3:.0f}s")
        finally:
            await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
