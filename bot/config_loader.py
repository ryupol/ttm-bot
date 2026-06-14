import os
from pathlib import Path
import yaml
from dotenv import load_dotenv

BASE = Path(__file__).parent.parent / "config"
SECRETS = Path(__file__).parent.parent / "secrets" / ".env"


def _yaml(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def load_settings() -> dict:
    return _yaml(BASE / "settings.yaml")


def load_concert(concert_name: str) -> dict:
    return _yaml(BASE / "concerts" / f"{concert_name}.yaml")


def load_mode(mode_name: str) -> dict:
    return _yaml(BASE / "modes" / f"{mode_name}.yaml")


def load_accounts() -> dict:
    if SECRETS.exists():
        load_dotenv(SECRETS)
    raw = _yaml(BASE / "accounts.yaml")
    for acc in raw.get("accounts", []):
        acc["email"] = os.environ.get(acc.pop("email_env", ""), "")
        acc["password"] = os.environ.get(acc.pop("pass_env", ""), "")
    return raw
