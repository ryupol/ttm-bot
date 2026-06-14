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
    choice = input("Enter your preferred zone (or press Enter to use config order): ").strip().upper()
    if not choice:
        print(f"[orchestrator] Using config zone order: {config_zones}")
        return config_zones
    if choice not in config_zones:
        print(f"[orchestrator] Zone '{choice}' not in config. Using config order.")
        return config_zones
    reordered = [choice] + [z for z in config_zones if z != choice]
    print(f"[orchestrator] Zone order: {reordered}")
    return reordered


def main():
    parser = argparse.ArgumentParser(description="TTM concert ticket bot")
    parser.add_argument("--concert", required=True, help="Concert config name (e.g. wu_destiny_2026)")
    parser.add_argument("--mode", help="Run mode: minimum | friend | paranoid")
    parser.add_argument("--debug", action="store_true", help="Pause at each page for DevTools inspection")
    args = parser.parse_args()

    settings = load_settings()
    if args.debug:
        settings["debug"] = True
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
    concert["zone_priority"] = _prompt_zone(concert)

    print(f"[orchestrator] Mode={mode_name}, concert={args.concert}, workers={len(mode['workers'])}")
    notifier.send(f"TTM Bot starting — mode={mode_name}, concert={args.concert}, {len(mode['workers'])} workers")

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
