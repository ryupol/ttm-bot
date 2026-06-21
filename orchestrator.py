#!/usr/bin/env python3
"""
Usage:
    # Login (day before sale) — run once per account
    python orchestrator.py --worker 1 --login
    python orchestrator.py --worker 2 --login

    # Booking (sale day) — one terminal per worker
    python orchestrator.py --concert <name> --worker 1 --sale-time "2026-07-01 10:00"
    python orchestrator.py --concert <name> --worker 2 --sale-time "2026-07-01 10:00"

    # Debug
    python orchestrator.py --concert <name> --worker 1 --debug --skip-clock-check

Options:
    --worker    Worker number (1, 2, 3 ...) — maps to account N in accounts.yaml
    --concert   Concert config name (without .yaml), required for booking
    --login     Login-only mode: pre-warm, login, store cookie, exit
    --debug     Pause at each page for DevTools inspection
    --fresh     Wipe bot_data/worker_N/ before launch (forces re-login)
"""
import argparse
import asyncio
import multiprocessing
import os
import random
import shutil
import sys
import time
from pathlib import Path

# Auto-load secrets/.env if present
_env_file = Path(__file__).parent / "secrets" / ".env"
if _env_file.exists():
    for _line in _env_file.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

from bot.config_loader import load_settings, load_accounts, load_concert
from bot.notifier import Notifier
from bot.worker import run_login_worker, run_worker


def worker_process(worker_id, concert, worker_spec, account, notifier, settings, start_event):
    asyncio.run(run_worker(
        worker_id=worker_id,
        account=account,
        concert=concert,
        worker_spec=worker_spec,
        notifier=notifier,
        settings=settings,
        start_event=start_event,
    ))


def _prompt_zone(concert: dict) -> list:
    config_zones = concert.get("zone_priority") or []
    print(f"\nConcert: {concert['event_url']}")
    if config_zones:
        print(f"Zone priority: {', '.join(config_zones)}")
        print("Falls back to first available if all sold.")
    else:
        print("No zone priority — picks first zone with available seats.")
    try:
        choice = input("Override zone (letter to put first, Enter to use above): ").strip().upper()
    except EOFError:
        choice = ""
    if not choice:
        return config_zones
    reordered = [choice] + [z for z in config_zones if z != choice]
    print(f"[orchestrator] Zone order: {reordered}")
    return reordered


def _copy_chrome_profile(worker_id: int):
    import platform
    if platform.system() == "Darwin":
        src = Path.home() / "Library/Application Support/Google/Chrome/Default"
    elif platform.system() == "Linux":
        src = Path.home() / ".config/google-chrome/Default"
    else:
        print("[orchestrator] --copy-profile: unsupported OS")
        return
    if not src.exists():
        print(f"[orchestrator] Chrome profile not found at {src}")
        return
    dst = Path(f"bot_data/worker_{worker_id}")
    dst.mkdir(parents=True, exist_ok=True)
    for fname in ("Cookies", "Cookies-journal", "Local State", "Preferences"):
        fsrc = src / fname
        if fsrc.exists():
            try:
                shutil.copy2(str(fsrc), str(dst / fname))
            except Exception as e:
                print(f"[orchestrator] copy {fname} → worker_{worker_id}: {e}")
    print(f"[orchestrator] Copied Chrome cookies → bot_data/worker_{worker_id}/")


def _wipe_worker_data(worker_id: int):
    p = Path(f"bot_data/worker_{worker_id}")
    if p.exists():
        shutil.rmtree(p, ignore_errors=True)
        print(f"[orchestrator] Wiped {p}")


def _check_fresh_cooldown(worker_id: int, hours: float):
    if hours <= 0:
        return
    p = Path(f"bot_data/worker_{worker_id}")
    if not p.exists():
        return
    age_h = (time.time() - p.stat().st_mtime) / 3600
    if age_h < hours:
        print(f"\n{'!'*60}")
        print(f"[orchestrator] WARNING: bot_data/worker_{worker_id}/ is {age_h:.2f}h old (< {hours}h)")
        print("Akamai may flag fresh session. Consider waiting + pre-warming.")
        print(f"{'!'*60}")
        try:
            ans = input("Continue anyway? [y/N]: ").strip().lower()
        except EOFError:
            ans = "n"
        if ans != "y":
            raise SystemExit("[orchestrator] aborted (fresh-cooldown gate)")


def main():
    parser = argparse.ArgumentParser(description="TTM concert ticket bot")
    parser.add_argument("--worker", type=int, default=1,
                        help="Worker number (1, 2, 3 ...) — maps to account N in accounts.yaml")
    parser.add_argument("--concert", default=None,
                        help="Concert config name (without .yaml). Required for booking.")
    parser.add_argument("--login", action="store_true",
                        help="Login-only mode: pre-warm, login, store cookie, exit.")
    parser.add_argument("--debug", action="store_true",
                        help="Pause at each page for DevTools inspection.")
    parser.add_argument("--fresh", action="store_true",
                        help="Wipe bot_data/worker_N/ before launch (forces re-login).")
    parser.add_argument("--fresh-cooldown", type=float, default=0.0,
                        help="Warn if bot_data/worker_N/ younger than HOURS.")
    parser.add_argument("--skip-clock-check", action="store_true",
                        help="Skip NTP clock-drift check.")
    parser.add_argument("--sale-time",
                        help="Sale time e.g. '2026-07-01 10:00' Asia/Bangkok.")
    parser.add_argument("--browser", choices=["chromium", "chrome", "firefox", "webkit"],
                        help="Override browser (default: chrome).")
    parser.add_argument("--copy-profile", action="store_true",
                        help="Copy real Chrome cookies into bot_data/worker_N/ before launch.")
    args = parser.parse_args()

    wid = args.worker

    if args.fresh:
        _wipe_worker_data(wid)

    _check_fresh_cooldown(wid, args.fresh_cooldown)

    if not args.skip_clock_check and not args.login:
        try:
            sys.path.insert(0, str(Path(__file__).parent / "scripts"))
            import clock_sync_check
            if not clock_sync_check.check(max_drift_s=0.5):
                print("[orchestrator] ABORT: clock drift > 500ms. Run `sudo sntp -sS time.apple.com` or pass --skip-clock-check")
                raise SystemExit(1)
        except SystemExit:
            raise
        except Exception as e:
            print(f"[orchestrator] clock check skipped ({e})")

    settings = load_settings()
    if args.debug:
        settings["debug"] = True
    if args.browser:
        settings["browser_override"] = args.browser

    accounts_data = load_accounts()
    accounts = {a["id"]: a for a in accounts_data["accounts"]}

    account = accounts.get(wid)
    if not account:
        raise SystemExit(f"[orchestrator] Account {wid} not found in accounts.yaml")

    worker_spec = {"worker_id": wid, "account_id": wid, "browser": "chrome"}

    if args.copy_profile:
        _copy_chrome_profile(wid)

    tg_cfg = settings.get("telegram", {})
    tg_token = os.environ.get(tg_cfg.get("token_env", "TELEGRAM_TOKEN"))
    tg_chat = os.environ.get(tg_cfg.get("chat_id_env", "TELEGRAM_CHAT_ID"))
    notifier = Notifier(tg_token if tg_cfg.get("enabled") else None, tg_chat)

    # ── LOGIN-ONLY MODE ───────────────────────────────────────────────────────
    if args.login:
        print(f"\n[orchestrator] LOGIN MODE — worker {wid} ({account.get('email','?')})")
        ok = asyncio.run(run_login_worker(
            worker_id=wid,
            account=account,
            concert={},
            worker_spec=worker_spec,
            notifier=notifier,
            settings=settings,
        ))
        print(f"\n[orchestrator] Worker {wid}: {'✓ Cookie stored' if ok else '✗ FAILED'}")
        if ok:
            print(f"Run booking on sale day:")
            print(f"  python3 orchestrator.py --concert <name> --worker {wid} --sale-time \"YYYY-MM-DD HH:MM\"")
        return

    # ── BOOKING MODE ─────────────────────────────────────────────────────────
    if not args.concert:
        raise SystemExit("[orchestrator] --concert required for booking mode")

    concert = load_concert(args.concert)
    if args.sale_time:
        concert["sale_time"] = args.sale_time
    concert["zone_priority"] = _prompt_zone(concert)

    # Preflight: citizen_id required for live runs
    if not settings.get("debug"):
        if not (account.get("citizen_id") or "").strip():
            raise SystemExit(
                f"[orchestrator] ABORT: missing citizen_id for account {wid}. "
                "Set citizen_id_env in accounts.yaml and export env var, "
                "or run with --debug."
            )

    print(f"[orchestrator] Worker {wid} — concert={args.concert}, account={account.get('email','?')}")
    print(f"[orchestrator] Worker {wid} starting — {args.concert}")

    # Run inline (single process per terminal — no multiprocessing needed)
    ev = multiprocessing.Event()
    ev.set()  # no gate — start booking immediately after login
    try:
        asyncio.run(run_worker(
            worker_id=wid,
            account=account,
            concert=concert,
            worker_spec=worker_spec,
            notifier=notifier,
            settings=settings,
            start_event=ev,
        ))
    except KeyboardInterrupt:
        print(f"\n[orchestrator] Worker {wid} interrupted")

    print(f"[orchestrator] Worker {wid} done")


if __name__ == "__main__":
    main()
