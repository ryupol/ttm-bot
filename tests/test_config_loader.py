import os
from bot.config_loader import load_concert, load_accounts, load_mode, load_settings

def test_load_concert_example():
    concert = load_concert("example_concert")
    assert concert["performance_id"] == 590
    assert "zone_priority" in concert
    assert "selectors" in concert
    assert "seat_strategy" in concert

def test_load_settings():
    settings = load_settings()
    assert "mode" in settings
    assert "manual_solve_timeout" in settings

def test_load_mode_friend():
    mode = load_mode("friend")
    assert len(mode["workers"]) == 3
    browsers = [w["browser"] for w in mode["workers"]]
    assert "chromium" in browsers
    assert "firefox" in browsers
    assert "webkit" in browsers

def test_load_accounts():
    os.environ["ACCOUNT_1_EMAIL"] = "test@test.com"
    os.environ["ACCOUNT_1_PASS"] = "pass123"
    accounts = load_accounts()
    acc1 = next(a for a in accounts["accounts"] if a["id"] == 1)
    assert acc1["email"] == "test@test.com"
    assert acc1["password"] == "pass123"
