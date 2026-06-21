"""Anti-bot captcha detection, Turnstile pause, and OCR-based auto-solve."""
from __future__ import annotations

import asyncio
import random
import re
import time
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from patchright.async_api import Page

from bot.logger import ts


async def is_anti_bot_page(page: "Page") -> bool:
    """Return True if current page is the TTM anti-bot captcha challenge."""
    try:
        result = await page.evaluate("""() => {
            if (document.querySelector('img.yz')) return true;
            if (document.querySelector('form[action*="_captcha"]')) return true;
            const txt = document.body ? document.body.innerText : '';
            return (
                txt.includes('Request Cannot Be Processed') ||
                txt.includes('automated queries')
            );
        }""")
        return bool(result)
    except Exception:
        return False


async def has_turnstile(page: "Page") -> bool:
    """Return True if an unsolved Cloudflare Turnstile widget is present on the page."""
    try:
        return await page.evaluate("""() => {
            // Check for Turnstile iframe (rendered widget)
            const iframe = document.querySelector(
                'iframe[src*="challenges.cloudflare.com/cdn-cgi/challenge-platform"],' +
                'iframe[src*="challenges.cloudflare.com/turnstile"]'
            );
            if (!iframe) return false;
            // If token response field is empty → not yet solved
            const token = document.querySelector('input[name="cf-turnstile-response"]');
            if (token && token.value) return false;
            return true;
        }""")
    except Exception:
        return False


async def wait_for_turnstile(
    page: "Page",
    worker_id: int,
    notifier,
    timeout: int = 300,
) -> bool:
    """Pause and wait for the user to solve the Cloudflare Turnstile checkbox.

    Returns True once solved (token present) or widget gone. Returns False on timeout.
    """
    if not await has_turnstile(page):
        return True

    msg = f"Worker {worker_id}: Turnstile 'I'm not a robot' — tick the checkbox in browser, then press Enter"
    print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
    if notifier:
        try:
            notifier.send(msg)
        except Exception:
            pass

    deadline = time.time() + timeout
    while time.time() < deadline:
        if not await has_turnstile(page):
            print(f"{ts()} [worker {worker_id}] Turnstile solved")
            return True
        await asyncio.sleep(2)

    print(f"{ts()} [worker {worker_id}] Turnstile timeout after {timeout}s")
    return False


def _ocr_lowercase(png_bytes: bytes) -> str:
    """OCR captcha image → lowercase alphanumeric string. Requires tesseract + Pillow."""
    try:
        from PIL import Image, ImageFilter, ImageOps
        import pytesseract
    except ImportError:
        raise RuntimeError(
            "pytesseract/Pillow not installed. Run: pip install pytesseract Pillow && brew install tesseract"
        )
    img = Image.open(BytesIO(png_bytes)).convert("L")
    # Upscale for better OCR accuracy on small captcha images
    w, h = img.size
    img = img.resize((w * 3, h * 3), Image.LANCZOS)
    # Sharpen then threshold to clean B/W
    img = img.filter(ImageFilter.SHARPEN)
    img = img.point(lambda p: 255 if p > 140 else 0, "1").convert("L")
    text = pytesseract.image_to_string(
        img,
        config="--psm 8 -c tessedit_char_whitelist=abcdefghijklmnopqrstuvwxyz0123456789",
    )
    return re.sub(r"[^a-z0-9]", "", text.strip().lower())


async def solve_anti_bot(
    page: "Page",
    worker_id: int,
    notifier,
    settings: dict,
    max_attempts: int | None = None,
) -> bool:
    """Attempt to auto-solve the TTM anti-bot captcha via tesseract OCR.

    Returns True if the page cleared (success or wasn't captcha), False after exhausting retries.
    On False, caller should invoke manual_takeover.
    """
    if not await is_anti_bot_page(page):
        return True

    ocr_enabled = settings.get("captcha_ocr_enabled", True)
    if max_attempts is None:
        max_attempts = settings.get("captcha_max_attempts", 5)

    print(f"{ts()} [worker {worker_id}] Anti-bot captcha page detected")

    for attempt in range(1, max_attempts + 1):
        if not await is_anti_bot_page(page):
            print(f"{ts()} [worker {worker_id}] Anti-bot page cleared after {attempt - 1} attempt(s)")
            return True

        if not ocr_enabled:
            print(f"{ts()} [worker {worker_id}] OCR disabled — falling back to manual")
            return False

        print(f"{ts()} [worker {worker_id}] OCR solve attempt {attempt}/{max_attempts}")

        try:
            img_el = await page.query_selector("img.yz")
            if img_el is None:
                print(f"{ts()} [worker {worker_id}] captcha img.yz not found — reload")
                await page.reload(wait_until="domcontentloaded")
                await asyncio.sleep(random.uniform(1.0, 2.0))
                continue

            png_bytes = await img_el.screenshot()
            candidate = _ocr_lowercase(png_bytes)
        except RuntimeError as e:
            # tesseract/Pillow not installed
            print(f"{ts()} [worker {worker_id}] OCR unavailable: {e}")
            return False
        except Exception as e:
            print(f"{ts()} [worker {worker_id}] OCR error ({e}) — reload and retry")
            await page.reload(wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(1.0, 2.0))
            continue

        if len(candidate) < 3:
            print(f"{ts()} [worker {worker_id}] OCR yielded '{candidate}' (too short) — reload for fresh captcha")
            await page.reload(wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(1.0, 2.0))
            continue

        print(f"{ts()} [worker {worker_id}] OCR candidate: '{candidate}' — submitting")

        try:
            inp = await page.query_selector("input[name='response']")
            if inp is None:
                await page.reload(wait_until="domcontentloaded")
                await asyncio.sleep(random.uniform(1.0, 2.0))
                continue
            await inp.fill("")
            await asyncio.sleep(random.uniform(0.3, 0.7))
            await inp.type(candidate, delay=random.randint(60, 150))
            await asyncio.sleep(random.uniform(0.5, 1.0))
            await page.click("form.fors input[type='submit'], form.fors .btn")
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
        except Exception as e:
            print(f"{ts()} [worker {worker_id}] Submit error ({e}) — reload and retry")
            await page.reload(wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(1.0, 2.0))
            continue

        await asyncio.sleep(random.uniform(0.8, 1.5))

    print(f"{ts()} [worker {worker_id}] OCR exhausted {max_attempts} attempts — manual takeover needed")
    return False
