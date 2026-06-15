#!/usr/bin/env python3
"""
Usage:
    python orchestrator.py --concert <concert_name> [--mode minimum|friend|paranoid] [--debug]

Options:
    --concert   Concert config name (without .yaml), required
    --mode      Run mode: minimum | friend | paranoid (default: from settings.yaml)
    --debug     Pause at each page for DevTools inspection
"""
import argparse
import asyncio
import multiprocessing
import os
import random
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

from bot.config_loader import load_settings, load_mode, load_accounts, load_concert
from bot.notifier import Notifier
from bot.flow import run_worker


def worker_process(worker_id, concert, worker_spec, account, proxy_config, notifier, settings):
    asyncio.run(run_worker(
        worker_id=worker_id,
        account=account,
        concert=concert,
        worker_spec=worker_spec,
        proxy_config=proxy_config,
        notifier=notifier,
        settings=settings,
    ))


def _prompt_zone(concert: dict) -> list:
    config_zones = concert["zone_priority"]
    print(f"\nConcert: {concert['event_url']}")
    print(f"Zones in config order: {', '.join(config_zones)}")
    print("Bot picks seats from CENTER of chosen zone, expands outward if needed.")
    try:
        choice = input("Enter your preferred zone (or press Enter to use config order): ").strip().upper()
    except EOFError:
        choice = ""
    if not choice:
        print(f"[orchestrator] Using config zone order: {config_zones}")
        return config_zones
    if choice not in config_zones:
        print(f"[orchestrator] Zone '{choice}' not in config. Using config order.")
        return config_zones
    reordered = [choice] + [z for z in config_zones if z != choice]
    print(f"[orchestrator] Zone order: {reordered}")
    return reordered


async def _setup_session():
    """Launch patchright Chrome (same engine bot uses). User logs in manually.
    Press Enter in terminal when done. Storage persists to bot_data/worker_1/."""
    from patchright.async_api import async_playwright
    from pathlib import Path
    data_dir = Path("bot_data/worker_1").resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = load_settings()
    base_url = settings.get("base_url", "https://www.thaiticketmajor.com")

    print(f"[setup] Launching patchright Chrome (Akamai-bypass build)")
    print(f"[setup] 1. Log in at the signin page")
    print(f"[setup] 2. After homepage shows you logged in, return to THIS terminal")
    print(f"[setup] 3. Press Enter here to save and exit (do NOT close browser manually)")

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(data_dir),
            channel="chrome",
            headless=False,
            no_viewport=True,
            locale="th-TH",
            timezone_id="Asia/Bangkok",
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(f"{base_url}/user/signin.php")

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, input, "[setup] Press Enter when logged in: ")

        # Verify before closing.
        try:
            await page.goto(f"{base_url}/index.html", wait_until="domcontentloaded", timeout=20000)
            signin_btn = await page.query_selector("button.btn-signin")
            if signin_btn is None:
                print("[setup] Login confirmed (no btn-signin on homepage)")
            else:
                print("[setup] WARNING: still see signin button on homepage. Login may not have persisted.")
        except Exception as e:
            print(f"[setup] Verify failed: {e}")

        await ctx.close()
    print("[setup] Session saved to", data_dir)


def main():
    parser = argparse.ArgumentParser(description="TTM concert ticket bot")
    parser.add_argument("--concert", default="wu_destiny_2026", help="Concert config name (e.g. wu_destiny_2026)")
    parser.add_argument("--mode", help="Run mode: minimum | friend | paranoid")
    parser.add_argument("--debug", action="store_true", help="Pause at each page for DevTools inspection")
    parser.add_argument("--setup", action="store_true", help="Manual login session warmup (rarely needed; bot now auto-pauses for manual login if auto fails)")
    parser.add_argument("--sale-time", help="Sale time (e.g. '2026-06-30 10:00' Asia/Bangkok). Bot waits then 1s refresh from T-60s.")
    parser.add_argument("--browser", choices=["chromium", "chrome", "firefox", "webkit"],
                        help="Override browser. chrome=system Chrome (recommended for Akamai bypass).")
    args = parser.parse_args()

    if args.setup:
        asyncio.run(_setup_session())
        return

    settings = load_settings()
    if args.debug:
        settings["debug"] = True
    if args.browser:
        settings["browser_override"] = args.browser
        print(f"[orchestrator] Browser override: {args.browser}")
    mode_name = args.mode or settings.get("mode", "friend")
    mode = load_mode(mode_name)
    accounts_data = load_accounts()
    accounts = {a["id"]: a for a in accounts_data["accounts"]}
    proxies = accounts_data.get("proxies", {})

    tg_cfg = settings.get("telegram", {})
    tg_token = os.environ.get(tg_cfg.get("token_env", "TELEGRAM_TOKEN"))
    tg_chat = os.environ.get(tg_cfg.get("chat_id_env", "TELEGRAM_CHAT_ID"))
    notifier = Notifier(tg_token if tg_cfg.get("enabled") else None, tg_chat)

    concert = load_concert(args.concert)
    if args.sale_time:
        concert["sale_time"] = args.sale_time
    concert["zone_priority"] = _prompt_zone(concert)

    # Preflight: real citizen_id required for live runs.
    # TTM locks the id to a concert on first verify submit even on failure,
    # so a missing/random id wastes the slot for the holder.
    if not settings.get("debug"):
        missing = []
        for spec in mode["workers"]:
            acc = accounts.get(spec["account_id"])
            if acc and not (acc.get("citizen_id") or "").strip():
                missing.append(spec["account_id"])
        if missing:
            raise SystemExit(
                f"[orchestrator] ABORT: missing citizen_id for accounts: {missing}. "
                "Set citizen_id_env in config/accounts.yaml and export the env vars, "
                "or run with --debug to allow random fake ids."
            )

    print(f"[orchestrator] Mode={mode_name}, concert={args.concert}, workers={len(mode['workers'])}")
    notifier.send(f"TTM Bot starting — mode={mode_name}, {len(mode['workers'])} workers")

    debug_mode = settings.get("debug", False)

    # Debug mode: run first worker inline (main process has terminal stdin).
    # Multi-process debug is useless — only one process can read /dev/tty.
    if debug_mode:
        spec = next(
            (s for s in mode["workers"] if accounts.get(s["account_id"])),
            None
        )
        if spec:
            wid = spec["worker_id"]
            account = accounts[spec["account_id"]]
            proxy_config = proxies.get(spec.get("proxy_id")) if spec.get("proxy_id") else None
            print(f"[orchestrator] DEBUG: running worker {wid} inline (stdin attached)")
            try:
                asyncio.run(run_worker(
                    worker_id=wid,
                    account=account,
                    concert=concert,
                    worker_spec=spec,
                    proxy_config=proxy_config,
                    notifier=notifier,
                    settings=settings,
                ))
            except KeyboardInterrupt:
                print("\n[orchestrator] Debug interrupted")
        return

    # Live mode: parallel processes with staggered spawns.
    processes = []
    for spec in mode["workers"]:
        wid = spec["worker_id"]
        account = accounts.get(spec["account_id"])
        if not account:
            print(f"[orchestrator] Account {spec['account_id']} not found, skipping worker {wid}")
            continue
        proxy_config = proxies.get(spec.get("proxy_id")) if spec.get("proxy_id") else None

        p = multiprocessing.Process(
            target=worker_process,
            args=(wid, concert, spec, account, proxy_config, notifier, settings),
            name=f"worker-{wid}",
        )
        p.start()
        processes.append(p)
        print(f"[orchestrator] Started worker {wid} ({spec['browser']}, proxy={spec.get('proxy_id')})")
        # Stagger spawns so all workers don't hammer the server at the exact
        # same instant (Akamai/WAF flag for bot patterns).
        time.sleep(random.uniform(0.5, 2.0))

    try:
        for p in processes:
            p.join()
    except KeyboardInterrupt:
        print("\n[orchestrator] Interrupted — stopping all workers")
        for p in processes:
            p.terminate()

    print("[orchestrator] Done")


if __name__ == "__main__":
    main()
