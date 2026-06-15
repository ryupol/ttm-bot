"""Tests for page classifier and dispatch helpers in bot/flow.py."""
from bot.flow import _classify_page, _is_known_page


# ---------------------------------------------------------------------------
# _classify_page
# ---------------------------------------------------------------------------

def test_classify_signin():
    assert _classify_page("https://www.thaiticketmajor.com/user/signin.php") == "login"

def test_classify_verify_condition():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/verify_condition.php?query=458") == "verify_condition"

def test_classify_verify():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/verify.php?k=abc") == "verify"

def test_classify_queue():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/queue?query=458") == "queue"

def test_classify_zones():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/zones.php?query=458&rdId=81556") == "zones"

def test_classify_fixed():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/fixed.php?k=abc&zone=C1&round=81556") == "fixed"

def test_classify_payment():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/paymentall.php?k=abc") == "payment"

def test_classify_error():
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/error.php?errcode=9") == "error"

def test_classify_event():
    assert _classify_page("https://www.thaiticketmajor.com/performance/once-again.html") == "event"

def test_classify_home():
    assert _classify_page("https://www.thaiticketmajor.com/index.html") == "home"

def test_classify_unknown_intermediate_redirect():
    # booking domain root — brief redirect, not a real page
    assert _classify_page("https://booking.thaiticketmajor.com/booking/3m/something_else.php") == "unknown"

def test_classify_verify_condition_before_verify():
    # verify_condition must match before verify (both contain 'verify')
    url = "https://booking.thaiticketmajor.com/booking/3m/verify_condition.php"
    assert _classify_page(url) == "verify_condition"
    assert _classify_page(url) != "verify"


# ---------------------------------------------------------------------------
# _is_known_page (legacy helper, still used in a few spots)
# ---------------------------------------------------------------------------

def test_is_known_page_zones():
    assert _is_known_page("https://booking.thaiticketmajor.com/booking/3m/zones.php?query=458")

def test_is_known_page_performance():
    assert _is_known_page("https://www.thaiticketmajor.com/performance/once-again.html")

def test_is_known_page_unknown():
    # something completely off-site or random redirect
    assert not _is_known_page("https://ads.doubleclick.net/something")
