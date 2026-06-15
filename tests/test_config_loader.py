import os
from bot.config_loader import load_concert, load_accounts, load_mode, load_settings

def test_load_concert_example():
    concert = load_concert("example_concert")
    assert "event_url" in concert
    assert "zone_priority" in concert
    assert "seat_strategy" in concert
    assert concert["ticket_count"] == 4

def test_load_settings():
    settings = load_settings()
    assert "mode" in settings
    assert "manual_solve_timeout" in settings

def test_load_mode_friend():
    mode = load_mode("friend")
    assert len(mode["workers"]) >= 1
    assert all("worker_id" in w and "browser" in w for w in mode["workers"])

def test_load_accounts():
    # Account 2 uses env-var-name pattern (ACCOUNT_2_EMAIL etc) — test that resolution works.
    # Account 1 has inline credentials directly in yaml, so env override has no effect.
    os.environ["ACCOUNT_2_EMAIL"] = "test@test.com"
    os.environ["ACCOUNT_2_PASS"] = "pass123"
    os.environ["ACCOUNT_2_CITIZEN_ID"] = "1234567890123"
    accounts = load_accounts()
    acc2 = next(a for a in accounts["accounts"] if a["id"] == 2)
    assert acc2["email"] == "test@test.com"
    assert acc2["password"] == "pass123"
    assert acc2["citizen_id"] == "1234567890123"


def test_load_accounts_inline_credentials():
    # Account 1 has credentials written directly in yaml (not env var names).
    # Config loader should return them as-is.
    accounts = load_accounts()
    acc1 = next(a for a in accounts["accounts"] if a["id"] == 1)
    assert "@" in acc1["email"]          # email-shaped direct value
    assert acc1["citizen_id"].isdigit()  # digit id direct value
