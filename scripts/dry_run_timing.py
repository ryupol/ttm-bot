#!/usr/bin/env python3
"""
Dry-run rehearsal harness. Simulates a sale_time N seconds in the future on a
chosen concert URL, runs a single worker through the event handler, parses the
per-worker timing log, and reports detection_lag / refresh interval / queue lag.

Usage:
    python3 scripts/dry_run_timing.py --url https://www.thaiticketmajor.com/concert/foo.html
    python3 scripts/dry_run_timing.py --url ... --worker-id 1 --simulate-sale-offset 90

Reads worker timing logs from logs/. Run AFTER chunk 1 timing log is wired.
"""
import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.flow import run_worker  # noqa: E402
from bot.notifier import Notifier  # noqa: E402


async def _run(args):
    sale_time_str = (datetime.now(timezone(timedelta(hours=7))) + timedelta(seconds=args.simulate_sale_offset)).strftime("%Y-%m-%d %H:%M")
    # round up to next minute? Use precise ISO instead
    sale_time_iso = (datetime.now(timezone(timedelta(hours=7))) + timedelta(seconds=args.simulate_sale_offset)).isoformat(timespec="seconds")
    print(f"[dry_run] simulated sale_time = {sale_time_iso}")

    concert = {
        "event_url": args.url,
        "ticket_count": 1,
        "zone_priority": [],
        "seat_strategy": {"prefer_center": True},
        "sale_time": sale_time_iso,
        "wait_for_sale": True,
        "queue_indicators": {
            "verify_url_pattern": "/verify.php",
            "queue_url_pattern": "/queue",
            "captcha_selector": "iframe[src*='captcha']",
            "puzzle_selector": ".puzzle-container",
        },
    }
    worker_spec = {"worker_id": args.worker_id, "browser": "chrome", "mobile": False}
    settings = {
        "base_url": "https://www.thaiticketmajor.com",
        "headless": False,
        "browser_override": "chrome",
        "manual_solve_timeout": 60,
    }
    account = {"id": args.worker_id, "email": "dryrun@example.com", "citizen_id": ""}
    notifier = Notifier(None, None)

    # No start_event = run immediately
    try:
        await asyncio.wait_for(
            run_worker(
                worker_id=args.worker_id,
                account=account,
                concert=concert,
                worker_spec=worker_spec,
                notifier=notifier,
                settings=settings,
                start_event=None,
            ),
            timeout=args.simulate_sale_offset + 120,
        )
    except asyncio.TimeoutError:
        print("[dry_run] worker timed out — collecting log anyway")
    except Exception as e:
        print(f"[dry_run] worker exited: {e}")

    _report(args.worker_id)


def _report(worker_id: int):
    logs_dir = Path("logs")
    if not logs_dir.exists():
        print("[dry_run] no logs/ dir")
        return
    files = sorted(logs_dir.glob(f"worker_{worker_id}_*.log"), key=lambda p: p.stat().st_mtime)
    if not files:
        print(f"[dry_run] no log file for worker {worker_id}")
        return
    log = files[-1]
    print(f"[dry_run] parsing {log}")
    events = []
    for line in log.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        try:
            ts_str, *rest = line.split(" ", 1)
            ts = datetime.fromisoformat(ts_str)
            kvs = dict(p.split("=", 1) for p in rest[0].split(" ") if "=" in p)
            events.append((ts, kvs))
        except Exception:
            pass
    if not events:
        print("[dry_run] log empty")
        return

    by_event = {}
    for ts, kvs in events:
        ev = kvs.get("event", "?")
        by_event.setdefault(ev, []).append((ts, kvs))

    t0 = by_event.get("T+0", [(None, {})])[0][0]
    button = by_event.get("button_detected", [(None, {})])[0][0]
    queue = by_event.get("queue_enter", [(None, {})])[0][0]
    refreshes = by_event.get("refresh_tick", [])

    print("\n=== TIMING REPORT ===")
    if t0 and button:
        print(f"  detection_lag (button - T+0): {(button - t0).total_seconds()*1000:.0f} ms")
    if t0 and queue:
        print(f"  queue_enter lag (queue - T+0): {(queue - t0).total_seconds()*1000:.0f} ms")
    if len(refreshes) >= 2:
        deltas = [
            (refreshes[i + 1][0] - refreshes[i][0]).total_seconds() * 1000
            for i in range(len(refreshes) - 1)
        ]
        print(f"  refreshes: {len(refreshes)}, avg interval: {sum(deltas)/len(deltas):.0f} ms")
    print(f"  total events: {len(events)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--worker-id", type=int, default=99)
    ap.add_argument("--simulate-sale-offset", type=float, default=90,
                    help="seconds in future to set simulated sale_time")
    args = ap.parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
