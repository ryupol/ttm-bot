"""verify.php — citizen-ID submit."""
from __future__ import annotations

import asyncio
import random

from patchright.async_api import Page

from bot.config_loader import _gen_thai_id
from bot.logger import ts


async def handle_verify(page, concert, ctx, worker_id, notifier, settings, debug):
    await do_verify(page, concert, worker_id, ctx.get("account", {}), ctx=ctx, debug=debug)
    return "ok"


async def do_verify(
    page: Page,
    concert: dict,
    worker_id: int,
    account: dict,
    ctx: dict | None = None,
    debug: bool = False,
) -> None:
    """Submit citizen-ID on verify.php.

    CRITICAL: TTM locks a citizen_id to a concert on first submit even on
    failure. Always retry with the same id — never swap alternates.
    Real id is required for live runs (the holder must attend).
    """
    verify_pattern = concert["queue_indicators"].get("verify_url_pattern", "/verify.php")
    if verify_pattern not in page.url:
        print(f"{ts()} [worker {worker_id}] Skipping verify — URL not on verify page ({page.url})")
        return

    real_cid = (account or {}).get("citizen_id", "").strip()
    if real_cid:
        cid, cid_source = real_cid, "account"
    else:
        if not debug:
            raise RuntimeError(
                f"No citizen_id for account {account.get('id', '?')}. "
                "Set citizen_id_env in accounts.yaml + export the env var, "
                "or run with --debug to use a random fake id."
            )
        cid, cid_source = _gen_thai_id(), "debug-random"

    if ctx is not None:
        ctx["citizen_id_used"] = cid

    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        print(f"{ts()} [worker {worker_id}] Verify attempt {attempt}: citizen_id={cid} ({cid_source})")
        try:
            await page.wait_for_selector("button.verify-method-btn[data-method='thaiid']", timeout=10000)
            await asyncio.sleep(random.randint(100, 300) / 1000)
            await page.click("button.verify-method-btn[data-method='thaiid']")
            await page.wait_for_selector("input#txt_verifycode", timeout=5000)
            await asyncio.sleep(random.randint(100, 200) / 1000)
            await page.fill("input#txt_verifycode", "")
            await page.fill("input#txt_verifycode", cid)
            await asyncio.sleep(random.randint(300, 600) / 1000)
            await page.click("button#btnconfirm")
            try:
                await page.wait_for_url(lambda url: verify_pattern not in url, timeout=10000)
                print(f"{ts()} [worker {worker_id}] Verify passed -> {page.url}")
                return
            except Exception:
                # Transient (slow server / JS state). Retry SAME id — it is now locked.
                print(
                    f"{ts()} [worker {worker_id}] Still on verify after submit, "
                    "retry SAME id (id locked to concert on first submit)"
                )
        except Exception as e:
            print(f"{ts()} [worker {worker_id}] Verify attempt {attempt} error: {e}")

    raise RuntimeError(f"Verify failed after {max_attempts} attempts (citizen_id={cid})")
