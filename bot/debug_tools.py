"""Akamai challenge detection, manual takeover, and debug-pause helpers."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Optional

from patchright.async_api import Page

from bot.logger import ts, inject_interaction_logger


# ---------------------------------------------------------------------------
# /dev/tty helper (multiprocessing: each worker in its own process, so one
# process owns the terminal at a time)
# ---------------------------------------------------------------------------

_TTY = None


def _get_tty():
    global _TTY
    if _TTY is None or _TTY.closed:
        try:
            _TTY = open("/dev/tty", "r")
        except Exception:
            _TTY = None
    return _TTY


# ---------------------------------------------------------------------------
# Akamai bot-challenge detection
# ---------------------------------------------------------------------------

async def check_akamai_challenge(page: Page, worker_id: int, notifier=None) -> bool:
    """Detect Akamai 'I'm not a robot / Proceed' challenge. Pauses for manual solve."""
    try:
        found = await page.evaluate("""() => {
            const txt = document.body ? document.body.innerText : '';
            return (
                txt.includes("I'm not a robot") ||
                txt.includes('Please confirm you') ||
                txt.includes('Powered and protected by')
            );
        }""")
    except Exception:
        return False
    if not found:
        return False

    msg = (
        f"Worker {worker_id}: Akamai challenge — "
        "solve in browser (check 'I'm not a robot' + Proceed)"
    )
    print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
    if notifier:
        try:
            notifier.send(msg)
        except Exception:
            pass

    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            still = await page.evaluate("""() => {
                const txt = document.body ? document.body.innerText : '';
                return (
                    txt.includes("I'm not a robot") ||
                    txt.includes('Please confirm you')
                );
            }""")
            if not still:
                print(f"{ts()} [worker {worker_id}] Akamai challenge cleared")
                return True
        except Exception:
            pass
        await asyncio.sleep(2)

    raise TimeoutError("Akamai challenge not solved in 5min")


# ---------------------------------------------------------------------------
# Manual takeover
# ---------------------------------------------------------------------------

async def manual_takeover(
    page: Page,
    worker_id: int,
    notifier,
    reason: str,
    timeout: int = 600,
) -> None:
    """Notify Telegram (screenshot + page info) and wait for Enter in terminal."""
    msg = f"Worker {worker_id} NEEDS HELP — {reason}\nFix in browser then press Enter in terminal."
    print(f"\n{'='*60}\n{msg}\n{'='*60}\n")

    shot_path: Optional[Path] = None
    page_kind = "unknown"
    try:
        from bot.pages.classifier import classify_page
        page_kind = classify_page(page.url)
    except Exception:
        pass

    try:
        shots_dir = Path("debug_screenshots")
        shots_dir.mkdir(exist_ok=True)
        safe = reason[:40].replace(" ", "_").replace("/", "_").replace(":", "_")
        shot_path = shots_dir / f"worker{worker_id}_takeover_{safe}.png"
        html_path = shots_dir / f"worker{worker_id}_takeover_{safe}.html"
        await page.screenshot(path=str(shot_path))
        html_path.write_text(await page.content())
        print(f"{ts()} [worker {worker_id}] Takeover dump: {shot_path}  {html_path}")
    except Exception as e:
        print(f"{ts()} [worker {worker_id}] Takeover screenshot failed: {e}")
        shot_path = None

    if notifier:
        if shot_path:
            # Photo carries all context — skip redundant text message
            try:
                notifier.send_photo(
                    str(shot_path),
                    caption=f"W{worker_id} STUCK [{page_kind}]\n{reason[:200]}",
                )
            except Exception:
                try:
                    notifier.send(msg)
                except Exception:
                    pass
        else:
            try:
                notifier.send(msg)
            except Exception:
                pass

    tty = _get_tty()
    if tty is None:
        print(f"{ts()} [worker {worker_id}] No /dev/tty — async-sleeping {timeout}s for manual fix")
        await asyncio.sleep(timeout)
    else:
        print(f"{ts()} [worker {worker_id}] Press Enter when ready to continue: ", end="", flush=True)
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, tty.readline)
        except Exception:
            await asyncio.sleep(timeout)

    print(f"{ts()} [worker {worker_id}] Resuming after manual takeover (url={page.url})")


# ---------------------------------------------------------------------------
# Debug pause
# ---------------------------------------------------------------------------

class DebugAbort(Exception):
    pass


async def debug_pause(page: Page, worker_id: int, label: str, debug: bool) -> None:
    """In debug mode: dump page state and wait for Enter (or 'd' re-dump / 'q' abort)."""
    if not debug:
        return

    from bot.pages.classifier import classify_page  # late import to avoid circular

    shots_dir = Path("debug_screenshots")
    shots_dir.mkdir(exist_ok=True)
    await inject_interaction_logger(page, worker_id, classify_page(page.url))

    while True:
        print(f"\n[DEBUG worker {worker_id}] PAUSED at: {label}")
        print(f"{ts()} [DEBUG] URL: {page.url}")
        try:
            print(f"{ts()} [DEBUG] Title: {await page.title()}")
        except Exception:
            pass

        safe = label.replace(" ", "_").replace("/", "_")
        shot = shots_dir / f"worker{worker_id}_pause_{safe}.png"
        html = shots_dir / f"worker{worker_id}_pause_{safe}.html"
        try:
            await page.screenshot(path=str(shot), full_page=True)
            html.write_text(await page.content())
            print(f"{ts()} [DEBUG] Screenshot: {shot}")
            print(f"{ts()} [DEBUG] HTML dump: {html}")
        except Exception as e:
            print(f"{ts()} [DEBUG] dump failed: {e}")

        print("[DEBUG] Commands: 'd' re-dump | 'c' continue | 'q' abort | (Enter = re-dump):")

        def _read_tty() -> str:
            tty = _get_tty()
            if tty is None:
                return ""
            try:
                return tty.readline()
            except Exception:
                return ""

        choice = (await asyncio.get_event_loop().run_in_executor(None, _read_tty)).strip().lower()
        if choice == "c":
            return
        if choice == "q":
            raise DebugAbort("user aborted in debug")
