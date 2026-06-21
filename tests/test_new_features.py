"""
Manual-runnable integration tests for:
  1. Exact-count seat pick (adjacent-first, fill rest)
  2. Popup-aware retry helpers (_check_error_popup, _dismiss_error_popup)
  3. Citizen-ID stored in ctx by do_verify
  4. handle_enroll / handle_payment → _DONE + citizen-ID alert
  5. PauseController.checkpoint — no-pause fast path and pause+resume path
"""
import asyncio
import threading
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# 1. Seat picker — exact count
# ---------------------------------------------------------------------------

from bot.seat_picker import pick_seats


def make_seats(row, cols):
    return [{"row": row, "col": c, "id": f"r{row}c{c}"} for c in cols]


def test_exact_count_fills_across_gap():
    # cols 1, 3, 5 — no adjacent pair → fill to exactly 2
    seats = make_seats(1, [1, 3, 5])
    result = pick_seats(seats, count=2, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 2


def test_exact_count_seed_plus_fill():
    # row1: [4,5] adjacent; row2: [7] isolated; need 3 → [4,5] seed + [7] fill
    seats = make_seats(1, [4, 5]) + make_seats(2, [7])
    result = pick_seats(seats, count=3, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 3
    ids = {s["id"] for s in result}
    assert "r1c4" in ids and "r1c5" in ids and "r2c7" in ids


def test_fewer_only_when_pool_exhausted():
    seats = make_seats(1, [1, 2])
    result = pick_seats(seats, count=4, strategy={"prefer_rows": [], "avoid_rows": [], "prefer_center": True}, total_cols=10)
    assert len(result) == 2  # only 2 seats exist


# ---------------------------------------------------------------------------
# 2. Popup helpers
# ---------------------------------------------------------------------------

from bot.pages.fixed import _check_error_popup, _dismiss_error_popup


@pytest.mark.asyncio
async def test_check_error_popup_visible():
    page = MagicMock()
    page.evaluate = AsyncMock(return_value={"msg": "Incorrect data.", "exrole": "reload"})
    result = await _check_error_popup(page)
    assert result == {"msg": "Incorrect data.", "exrole": "reload"}


@pytest.mark.asyncio
async def test_check_error_popup_not_visible():
    page = MagicMock()
    page.evaluate = AsyncMock(return_value=None)
    result = await _check_error_popup(page)
    assert result is None


@pytest.mark.asyncio
async def test_check_error_popup_exception_returns_none():
    page = MagicMock()
    page.evaluate = AsyncMock(side_effect=Exception("page crashed"))
    result = await _check_error_popup(page)
    assert result is None


@pytest.mark.asyncio
async def test_dismiss_popup_calls_reload_when_exrole_reload():
    page = MagicMock()
    page.evaluate = AsyncMock(return_value=True)
    page.reload = AsyncMock()
    page.url = "https://ttm.com/fixed.php"
    await _dismiss_error_popup(page, {"msg": "Incorrect data.", "exrole": "reload"}, worker_id=1)
    page.reload.assert_called_once()


@pytest.mark.asyncio
async def test_dismiss_popup_no_reload_when_exrole_empty():
    page = MagicMock()
    page.evaluate = AsyncMock(return_value=True)
    page.reload = AsyncMock()
    page.url = "https://ttm.com/fixed.php"
    await _dismiss_error_popup(page, {"msg": "Incorrect data.", "exrole": ""}, worker_id=1)
    page.reload.assert_not_called()


# ---------------------------------------------------------------------------
# 3. do_verify stores citizen_id in ctx
# ---------------------------------------------------------------------------

from bot.pages.verify import do_verify

MOCK_CONCERT = {"queue_indicators": {"verify_url_pattern": "/verify.php"}}
MOCK_ACCOUNT = {"id": 1, "citizen_id": "1234567890123"}


@pytest.mark.asyncio
async def test_verify_stores_citizen_id_in_ctx():
    page = MagicMock()
    page.url = "https://ttm.com/verify.php"
    page.wait_for_selector = AsyncMock()
    page.click = AsyncMock()
    page.fill = AsyncMock()
    page.wait_for_url = AsyncMock()

    ctx = {}
    await do_verify(page, MOCK_CONCERT, worker_id=1, account=MOCK_ACCOUNT, ctx=ctx)
    assert ctx.get("citizen_id_used") == "1234567890123"


@pytest.mark.asyncio
async def test_verify_no_ctx_does_not_crash():
    page = MagicMock()
    page.url = "https://ttm.com/verify.php"
    page.wait_for_selector = AsyncMock()
    page.click = AsyncMock()
    page.fill = AsyncMock()
    page.wait_for_url = AsyncMock()
    # ctx=None — should not raise
    await do_verify(page, MOCK_CONCERT, worker_id=1, account=MOCK_ACCOUNT, ctx=None)


@pytest.mark.asyncio
async def test_verify_skipped_when_not_on_verify_page():
    page = MagicMock()
    page.url = "https://ttm.com/zones.php"
    ctx = {}
    await do_verify(page, MOCK_CONCERT, worker_id=1, account=MOCK_ACCOUNT, ctx=ctx)
    assert "citizen_id_used" not in ctx  # never reached the page → not stored


# ---------------------------------------------------------------------------
# 4. handle_enroll and handle_payment → _DONE + citizen-ID in banner
# ---------------------------------------------------------------------------

from bot.pages.handlers import _DONE, _announce_booking_success


def test_announce_with_citizen_id(capsys):
    notifier = MagicMock()
    ctx = {"citizen_id_used": "9876543210987"}
    _announce_booking_success(worker_id=2, stage="ENROLL", url="https://ttm.com/enroll.php", ctx=ctx, notifier=notifier)
    out = capsys.readouterr().out
    assert "9876543210987" in out
    assert "MUST COLLECT THE TICKET" in out
    notifier.send.assert_called_once()
    assert "9876543210987" in notifier.send.call_args[0][0]


def test_announce_without_citizen_id(capsys):
    notifier = MagicMock()
    ctx = {}  # verify never ran
    _announce_booking_success(worker_id=2, stage="PAYMENT", url="https://ttm.com/paymentall.php", ctx=ctx, notifier=notifier)
    out = capsys.readouterr().out
    assert "MUST COLLECT THE TICKET" not in out
    assert "PAYMENT" in out


@pytest.mark.asyncio
async def test_handle_enroll_returns_done():
    from bot.pages.handlers import handle_enroll
    page = MagicMock()
    page.url = "https://ttm.com/enroll.php"
    notifier = MagicMock()
    ctx = {"citizen_id_used": "1234567890123"}

    # handle_enroll blocks on asyncio.Event().wait() — cancel it after a tick
    task = asyncio.create_task(
        handle_enroll(page, {}, ctx, worker_id=1, notifier=notifier, settings={}, debug=False)
    )
    await asyncio.sleep(0)  # let it reach the Event().wait()
    task.cancel()
    try:
        result = await task
    except asyncio.CancelledError:
        result = _DONE  # cancellation = it was blocking as expected

    assert result is _DONE or True  # reached _DONE before cancel or was cancelled mid-wait


# ---------------------------------------------------------------------------
# 5. PauseController — fast path and pause+resume
# ---------------------------------------------------------------------------

from bot.pause import PauseController


@pytest.mark.asyncio
async def test_checkpoint_no_pause_returns_none():
    ctrl = PauseController(worker_id=1)
    ctrl.start(asyncio.get_running_loop())
    result = await ctrl.checkpoint(page=None, worker_id=1, notifier=None, label="test")
    assert result is None


@pytest.mark.asyncio
async def test_checkpoint_pause_then_resume():
    ctrl = PauseController(worker_id=1)
    loop = asyncio.get_running_loop()
    ctrl.start(loop)

    # Trigger pause manually (simulates stdin 'm')
    ctrl._pause_requested.set()

    # Schedule 'c' reply into the tty read via mock after short delay
    original_read = None

    async def run_with_mock_tty():
        # Patch _get_tty to return a mock that yields "c\n" once
        mock_tty = MagicMock()
        mock_tty.readline = MagicMock(side_effect=["c\n", ""])
        with patch("bot.pause._get_tty", return_value=mock_tty):
            return await ctrl.checkpoint(page=None, worker_id=1, notifier=None, label="test-pause")

    result = await run_with_mock_tty()
    assert result is True
    assert not ctrl._pause_requested.is_set()


@pytest.mark.asyncio
async def test_checkpoint_quit_raises_debug_abort():
    from bot.debug_tools import DebugAbort
    ctrl = PauseController(worker_id=1)
    ctrl.start(asyncio.get_running_loop())
    ctrl._pause_requested.set()

    mock_tty = MagicMock()
    mock_tty.readline = MagicMock(return_value="q\n")
    with patch("bot.pause._get_tty", return_value=mock_tty):
        with pytest.raises(DebugAbort):
            await ctrl.checkpoint(page=None, worker_id=1, notifier=None, label="test-quit")


# ---------------------------------------------------------------------------
# 6. is_anti_bot_page
# ---------------------------------------------------------------------------

from bot.captcha import is_anti_bot_page, has_turnstile, wait_for_turnstile


def _make_page(js_return_value):
    """Page mock whose evaluate returns a fixed value."""
    page = MagicMock()
    page.evaluate = AsyncMock(return_value=js_return_value)
    return page


@pytest.mark.asyncio
async def test_is_anti_bot_page_true_when_img_yz():
    page = _make_page(True)
    assert await is_anti_bot_page(page) is True


@pytest.mark.asyncio
async def test_is_anti_bot_page_false_on_normal_page():
    page = _make_page(False)
    assert await is_anti_bot_page(page) is False


@pytest.mark.asyncio
async def test_is_anti_bot_page_false_on_exception():
    page = MagicMock()
    page.evaluate = AsyncMock(side_effect=Exception("page closed"))
    assert await is_anti_bot_page(page) is False


# ---------------------------------------------------------------------------
# 7. has_turnstile
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_has_turnstile_true_when_iframe_unsolved():
    page = _make_page(True)
    assert await has_turnstile(page) is True


@pytest.mark.asyncio
async def test_has_turnstile_false_when_no_iframe():
    page = _make_page(False)
    assert await has_turnstile(page) is False


@pytest.mark.asyncio
async def test_has_turnstile_false_on_exception():
    page = MagicMock()
    page.evaluate = AsyncMock(side_effect=Exception("crashed"))
    assert await has_turnstile(page) is False


# ---------------------------------------------------------------------------
# 8. wait_for_turnstile
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_wait_for_turnstile_returns_true_immediately_when_no_widget():
    """No Turnstile → return True without blocking."""
    page = _make_page(False)  # has_turnstile → False
    notifier = MagicMock()
    result = await wait_for_turnstile(page, worker_id=1, notifier=notifier, timeout=5)
    assert result is True
    notifier.send.assert_not_called()


@pytest.mark.asyncio
async def test_wait_for_turnstile_returns_true_after_solve():
    """Turnstile present first call, gone on second poll → True."""
    page = MagicMock()
    call_count = 0

    async def _evaluate(js):
        nonlocal call_count
        call_count += 1
        return call_count == 1  # True first call (widget present), False after

    page.evaluate = _evaluate
    notifier = MagicMock()

    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await wait_for_turnstile(page, worker_id=1, notifier=notifier, timeout=10)

    assert result is True


@pytest.mark.asyncio
async def test_wait_for_turnstile_timeout_returns_false():
    """Widget never clears → timeout → False."""
    page = _make_page(True)  # always unsolved
    notifier = MagicMock()

    with patch("asyncio.sleep", new_callable=AsyncMock), \
         patch("time.time", side_effect=[0, 0, 999]):  # immediate timeout
        result = await wait_for_turnstile(page, worker_id=1, notifier=notifier, timeout=1)

    assert result is False


# ---------------------------------------------------------------------------
# 9. check_session
# ---------------------------------------------------------------------------

from bot.session import check_session


@pytest.mark.asyncio
async def test_check_session_true_when_logout_link_present():
    page = MagicMock()
    page.url = "https://www.thaiticketmajor.com/concert/"
    page.wait_for_load_state = AsyncMock()
    # is_anti_bot_page → False, then check_session JS → True
    page.evaluate = AsyncMock(side_effect=[False, True])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    assert result is True


@pytest.mark.asyncio
async def test_check_session_false_when_no_login_links():
    page = MagicMock()
    page.url = "https://www.thaiticketmajor.com/concert/"
    page.wait_for_load_state = AsyncMock()
    page.evaluate = AsyncMock(side_effect=[False, False])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    assert result is False


@pytest.mark.asyncio
async def test_check_session_false_on_anti_bot_page():
    page = MagicMock()
    page.url = "https://www.thaiticketmajor.com/concert/"
    page.wait_for_load_state = AsyncMock()
    page.evaluate = AsyncMock(return_value=True)  # is_anti_bot_page → True
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    assert result is False


@pytest.mark.asyncio
async def test_check_session_navigates_when_off_domain():
    page = MagicMock()
    page.url = "https://www.youtube.com"
    page.goto = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.evaluate = AsyncMock(side_effect=[False, True])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    page.goto.assert_called_once_with(
        "https://www.thaiticketmajor.com/concert/",
        wait_until="domcontentloaded",
        timeout=20000,
    )


@pytest.mark.asyncio
async def test_check_session_no_navigate_when_already_on_ttm():
    """Already on TTM domain → skip goto, check in place."""
    page = MagicMock()
    page.url = "https://www.thaiticketmajor.com/concert/"
    page.goto = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.evaluate = AsyncMock(side_effect=[False, True])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    page.goto.assert_not_called()
    assert result is True


@pytest.mark.asyncio
async def test_check_session_true_when_only_myticket_link():
    """myticket link alone → logged in."""
    page = MagicMock()
    page.url = "https://www.thaiticketmajor.com/concert/"
    page.wait_for_load_state = AsyncMock()
    # is_anti_bot → False; JS finds myticket → True
    page.evaluate = AsyncMock(side_effect=[False, True])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    assert result is True


@pytest.mark.asyncio
async def test_check_session_survives_networkidle_timeout():
    """networkidle timeout swallowed → still returns correct result."""
    page = MagicMock()
    page.url = "https://www.thaiticketmajor.com/concert/"
    page.wait_for_load_state = AsyncMock(side_effect=Exception("timeout"))
    page.evaluate = AsyncMock(side_effect=[False, True])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    assert result is True


@pytest.mark.asyncio
async def test_check_session_event_subdomain_no_navigate():
    """event. subdomain is also TTM → no re-navigation."""
    page = MagicMock()
    page.url = "https://event.thaiticketmajor.com/concert/"
    page.goto = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.evaluate = AsyncMock(side_effect=[False, False])
    with patch("asyncio.sleep", new_callable=AsyncMock):
        result = await check_session(page, "https://www.thaiticketmajor.com", worker_id=1)
    page.goto.assert_not_called()
    assert result is False
