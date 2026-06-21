"""Session validation and login flow."""
from __future__ import annotations

import asyncio
import random

from patchright.async_api import Page

from bot.captcha import has_turnstile, is_anti_bot_page, solve_anti_bot, wait_for_turnstile
from bot.debug_tools import check_akamai_challenge
from bot.logger import ts
from bot.notifier import Notifier


_EXTERNAL_WARM_SITES = [
    # Search / info
    "https://www.google.com",
    "https://www.google.co.th",
    "https://www.wikipedia.org",
    "https://th.wikipedia.org",
    "https://www.google.com/maps",
    # Social / video
    "https://www.youtube.com",
    "https://www.facebook.com",
    "https://www.instagram.com",
    "https://twitter.com",
    "https://www.tiktok.com",
    "https://www.twitch.tv",
    "https://www.reddit.com",
    "https://www.pinterest.com",
    "https://www.linkedin.com",
    # Entertainment / streaming
    "https://www.netflix.com",
    "https://www.spotify.com",
    "https://www.imdb.com",
    "https://www.crunchyroll.com",
    # Games
    "https://www.pathofexile.com",
    "https://www.epicgames.com",
    "https://store.steampowered.com",
    "https://www.riotgames.com",
    "https://www.blizzard.com",
    "https://www.minecraft.net",
    "https://www.ign.com",
    "https://www.gamespot.com",
    # News
    "https://www.bbc.com",
    "https://www.cnn.com",
    "https://news.google.com",
    # E-commerce / lifestyle
    "https://shopee.co.th",
    "https://www.lazada.co.th",
    "https://www.amazon.com",
    "https://www.ebay.com",
    "https://www.booking.com",
    "https://www.airbnb.com",
    # Thai portals
    "https://www.sanook.com",
    "https://pantip.com",
    "https://www.kapook.com",
    "https://www.thairath.co.th",
    "https://www.mthai.com",
    "https://www.manager.co.th",
    "https://www.posttoday.com",
    "https://www.trueid.net",
    # Tech
    "https://www.github.com",
    "https://stackoverflow.com",
    "https://www.theverge.com",
    "https://techcrunch.com",
    "https://www.cloudflare.com",
]

_TTM_WARM_PATHS = ["/concert/", "/performance/"]


async def _dwell(page: Page, seconds_min: float, seconds_max: float) -> None:
    """Scroll + realistic mouse movement for a random dwell period.

    Akamai Bot Manager scores mousemove trajectories — scroll-only is a weak signal.
    Multi-step mouse.move generates the trajectory data that ages _abck trust.
    """
    deadline = asyncio.get_event_loop().time() + random.uniform(seconds_min, seconds_max)
    while asyncio.get_event_loop().time() < deadline:
        try:
            # Realistic cursor path: move to a random point in small steps
            x = random.randint(100, 1200)
            y = random.randint(100, 700)
            await page.mouse.move(x, y, steps=random.randint(8, 25))
            await asyncio.sleep(random.uniform(0.3, 0.8))
            # Scroll down
            await page.mouse.wheel(0, random.randint(200, 600))
            await asyncio.sleep(random.uniform(1.2, 2.8))
            # Occasional scroll back up + second mouse move
            if random.random() < 0.5:
                x2 = random.randint(100, 1200)
                y2 = random.randint(100, 700)
                await page.mouse.move(x2, y2, steps=random.randint(5, 15))
                await asyncio.sleep(random.uniform(0.2, 0.5))
                await page.mouse.wheel(0, -random.randint(80, 300))
                await asyncio.sleep(random.uniform(0.8, 1.8))
        except Exception:
            await asyncio.sleep(2)


def _is_detached(page: Page) -> bool:
    """Return True if the page frame has been detached (unusable)."""
    try:
        _ = page.url
        return False
    except Exception as e:
        return "detach" in str(e).lower() or "closed" in str(e).lower()


async def _recover_page(page: Page, worker_id: int) -> Page:
    """If frame detached, open a fresh page from the same context."""
    if not _is_detached(page):
        return page
    print(f"{ts()} [worker {worker_id}] Page frame detached — opening new page from context")
    ctx = page.context
    new_page = await ctx.new_page()
    try:
        await page.close()
    except Exception:
        pass
    return new_page


async def _prewarm_browse(
    page: Page,
    base_url: str,
    worker_id: int,
    external_sites: list[str] | None = None,
    ttm_pages: int = 5,
) -> Page:
    """Age Akamai _abck cookie by browsing TTM pages with realistic interaction.

    _abck is per-domain — only TTM pages feed TTM's Akamai sensor.
    External sites do nothing for TTM's trust score and cause frame-detach errors.
    External sites only run if caller explicitly provides external_sites (opt-in).
    Returns the page (may be a new page if the original frame detached).
    """
    # Optional external phase — only if explicitly configured (not recommended).
    if external_sites:
        pool = list(external_sites)
        random.shuffle(pool)
        for i, url in enumerate(pool[:4]):
            page = await _recover_page(page, worker_id)
            try:
                print(f"{ts()} [worker {worker_id}] Pre-warm external {i+1}/4: {url}")
                await page.goto(url, wait_until="domcontentloaded", timeout=10000)
                await _dwell(page, 2, 4)
            except Exception as e:
                err = str(e)
                print(f"{ts()} [worker {worker_id}] Pre-warm external error (non-fatal): {err}")
                if "detach" in err.lower() or "closed" in err.lower():
                    page = await _recover_page(page, worker_id)

    # TTM warm phase — browse TTM pages with mouse movement to build _abck trust.
    # Rotate through /concert/ and /performance/ for natural variety.
    paths = []
    for i in range(ttm_pages):
        paths.append(_TTM_WARM_PATHS[i % len(_TTM_WARM_PATHS)])
    for i, path in enumerate(paths):
        page = await _recover_page(page, worker_id)
        url = f"{base_url}{path}"
        try:
            print(f"{ts()} [worker {worker_id}] Pre-warm TTM {i+1}/{len(paths)}: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            await _dwell(page, 4, 8)
        except Exception as e:
            print(f"{ts()} [worker {worker_id}] Pre-warm TTM error (non-fatal): {e}")

    print(f"{ts()} [worker {worker_id}] Pre-warm complete — proceeding to login")
    return page



async def check_session(page: Page, base_url: str, worker_id: int) -> bool:
    """Validate session by checking for logout/myticket links on any TTM page."""
    if "thaiticketmajor.com" not in page.url:
        try:
            await page.goto(f"{base_url}/concert/", wait_until="domcontentloaded", timeout=20000)
        except Exception:
            pass
    try:
        await page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass
    # TTM loads session-dependent navbar via AJAX after networkidle — wait for it.
    await asyncio.sleep(3.0)
    # Anti-bot captcha page → definitely not logged in.
    if await is_anti_bot_page(page):
        print(f"{ts()} [worker {worker_id}] Session check: logged_in=False (anti-bot page)")
        return False
    # Positive marker: logout/myticket links only present when logged in.
    # Use broad href*= match (no path prefix) to cover both relative and absolute hrefs.
    logged_in = await page.evaluate("""
        () => {
            return (
                document.querySelector('a[href*="logout.php"]') !== null ||
                document.querySelector('a[href*="myticket.php"]') !== null ||
                document.querySelector('a[href*="/user/logout"]') !== null ||
                document.querySelector('a[href*="/user/myticket"]') !== null
            );
        }
    """)
    if not logged_in:
        # Dump nav/header HTML to help diagnose selector mismatches.
        try:
            nav_html = await page.evaluate("""
                () => {
                    const el = document.querySelector('nav, header, #header, .navbar, #navbar, .nav-bar');
                    return el ? el.outerHTML.slice(0, 2000) : document.body.innerHTML.slice(0, 2000);
                }
            """)
            print(f"{ts()} [worker {worker_id}] Session check: nav/header HTML snippet:\n{nav_html}")
        except Exception:
            pass
    print(f"{ts()} [worker {worker_id}] Session check: logged_in={logged_in}")
    return logged_in


async def login_if_needed(
    page: Page,
    account: dict,
    concert: dict,
    worker_id: int,
    notifier: Notifier,
    settings: dict,
) -> None:
    """Manual-only login.

    Akamai bot manager fingerprints Patchright form fills + button clicks
    differently from humans → auto-login risks 403 ban.
    Opens signin page, waits for human, then bot_data caches the session
    cookie so future runs skip this step.
    """
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")

    # Organic pre-warm: browse TTM pages before attempting login.
    # Ages Akamai _abck cookie + adds human-like traffic signal.
    # Skip if already logged in (cached session).
    external_sites = settings.get("prewarm_external_sites") or None
    ttm_pages = settings.get("prewarm_ttm_pages", 5)
    page = await _prewarm_browse(page, base_url, worker_id, external_sites=external_sites, ttm_pages=ttm_pages)

    # Solve TTM anti-bot captcha if it appeared during pre-warm.
    if await is_anti_bot_page(page):
        ok = await solve_anti_bot(page, worker_id, notifier, settings)
        if not ok:
            from bot.debug_tools import manual_takeover
            await manual_takeover(page, worker_id, notifier, "Anti-bot captcha — solve in browser then press Enter")

    await check_akamai_challenge(page, worker_id, notifier)

    # Re-check session after warm browse (cookie may have been valid all along)
    try:
        await page.wait_for_selector(
            "a[href*='/user/myticket.php'], a[href*='logout.php']",
            timeout=4000,
        )
        print(f"{ts()} [worker {worker_id}] Already logged in via saved session")
        return
    except Exception:
        pass

    # Use signin.php?redir=/concert/ — TTM redirects back to /concert/ after login,
    # never touching index.html which triggers the anti-bot captcha.
    # signin lives on event.thaiticketmajor.com (extracted from the login button href).
    signin_url = "https://event.thaiticketmajor.com/user/signin.php?redir=/concert/"
    try:
        await page.goto(signin_url, wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        print(f"{ts()} [worker {worker_id}] signin goto failed: {e}")

    # Auto-login attempt: fill form, submit. Fallback to manual if 403 or error.
    email = account.get("email", "").strip()
    password = account.get("password", "").strip()
    auto_ok = False
    if email and password:
        print(f"{ts()} [worker {worker_id}] Attempting auto-login ({email})")
        try:
            # signin.php full-page form id is frm-signin-page (popup modal is frm-signin)
            await page.wait_for_selector(
                "#frm-signin-page input[name='username']",
                timeout=8000,
            )
            await asyncio.sleep(random.uniform(0.8, 1.5))
            await page.fill("#frm-signin-page input[name='username']", email)
            await asyncio.sleep(random.uniform(0.4, 0.9))
            await page.fill("#frm-signin-page input[name='password']", password)
            await asyncio.sleep(random.uniform(0.6, 1.2))
            # Wait for Turnstile "I'm not a robot" checkbox before submitting.
            await wait_for_turnstile(page, worker_id, notifier)
            # Click submit — watch for 403 response
            blocked = False
            def _watch_403(resp):
                nonlocal blocked
                if resp.status == 403:
                    blocked = True
            page.on("response", _watch_403)
            await page.click("#frm-signin-page button[type='submit']")
            await asyncio.sleep(2.0)
            page.remove_listener("response", _watch_403)
            if blocked:
                print(f"{ts()} [worker {worker_id}] Auto-login got 403 — falling back to manual")
            else:
                # Wait for TTM to redirect away from signin.php (redir=/concert/ param)
                # before checking for logged-in selectors — they only exist on www.thaiticketmajor.com
                try:
                    await page.wait_for_url(
                        lambda u: "signin.php" not in u,
                        timeout=15000,
                    )
                    print(f"{ts()} [worker {worker_id}] Redirected to {page.url} after login")
                except Exception:
                    print(f"{ts()} [worker {worker_id}] Still on signin after 15s — may have failed")
                # Now check for logged-in markers
                logged_in = await check_session(page, base_url, worker_id)
                if logged_in:
                    print(f"{ts()} [worker {worker_id}] Auto-login success")
                    auto_ok = True
                else:
                    print(f"{ts()} [worker {worker_id}] Auto-login: session not confirmed — falling back to manual")
        except Exception as e:
            print(f"{ts()} [worker {worker_id}] Auto-login error ({e}) — falling back to manual")
    else:
        print(f"{ts()} [worker {worker_id}] No email/password in account config — manual login only")

    if not auto_ok:
        # Re-check before bothering the user — login may have landed after the selector timeout
        already_in = await check_session(page, base_url, worker_id)
        if already_in:
            print(f"{ts()} [worker {worker_id}] Auto-login confirmed on re-check — no manual needed")
            return
        msg = f"Worker {worker_id}: log in manually in browser ({email or '?'})"
        print(f"\n{'='*60}\n{msg}\n{'='*60}\n")
        try:
            notifier.send(msg)
        except Exception:
            pass
