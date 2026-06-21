import os
import random
from pathlib import Path
import yaml
from dotenv import load_dotenv


def _gen_thai_id() -> str:
    digits = [random.randint(1, 9)] + [random.randint(0, 9) for _ in range(11)]
    check = (11 - sum(d * (13 - i) for i, d in enumerate(digits)) % 11) % 10
    return "".join(map(str, digits)) + str(check)

BASE = Path(__file__).parent.parent / "config"
SECRETS = Path(__file__).parent.parent / "secrets" / ".env"


def _resolve_value(raw) -> str:
    """Resolve a yaml field that is either a direct value or an env var name.

    Rules (in order):
    1. Digits only  → direct value (citizen_id written inline as int or str)
    2. ALL_CAPS_ENV → env var name to look up
    3. anything else (email, password, mixed case) → direct value
    """
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    if s.isdigit():
        return s
    if s.upper() == s and all(c.isalnum() or c == "_" for c in s):
        return os.environ.get(s, "")
    return s


def _yaml(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def load_settings() -> dict:
    data = _yaml(BASE / "settings.yaml")
    data.setdefault("captcha_ocr_enabled", True)
    data.setdefault("captcha_max_attempts", 5)
    data.setdefault("prewarm_ttm_pages", 5)
    return data


def load_concert(concert_name: str) -> dict:
    data = _yaml(BASE / "concerts" / f"{concert_name}.yaml")
    data.setdefault("zone_priority", [])
    data.setdefault("ticket_count", 2)
    data.setdefault("seat_strategy", {})
    data["seat_strategy"].setdefault("prefer_center", True)
    data["seat_strategy"].setdefault("prefer_rows", [])
    data["seat_strategy"].setdefault("avoid_rows", [])
    data.setdefault("selectors", {})
    qi = data.setdefault("queue_indicators", {})
    qi.setdefault("queue_url_pattern", "/queue")
    qi.setdefault("verify_url_pattern", "/verify.php")
    qi.setdefault("captcha_selector", "img.captcha, iframe[src*='recaptcha']")
    qi.setdefault("puzzle_selector", ".puzzle-slider, .geetest")
    return data


def load_accounts() -> dict:
    if SECRETS.exists():
        load_dotenv(SECRETS)
    raw = _yaml(BASE / "accounts.yaml")
    for acc in raw.get("accounts", []):
        acc["email"] = _resolve_value(acc.pop("email_env", ""))
        acc["password"] = _resolve_value(acc.pop("pass_env", ""))
        # citizen_id_env: env var name ("ACCOUNT_1_CITIZEN_ID") or inline value.
        # NEVER auto-fill random: TTM locks the id on first verify submit.
        cid_raw = acc.pop("citizen_id_env", None)
        if cid_raw is not None:
            acc["citizen_id"] = _resolve_value(cid_raw)
        else:
            acc.setdefault("citizen_id", "")
    return raw
