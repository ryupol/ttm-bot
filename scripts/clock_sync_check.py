#!/usr/bin/env python3
"""
Verify local clock vs NTP. TTM sale opens at exact wall-clock T+0; even 500ms
of drift means the bot's first refresh fires after thousands of buyers.

Usage:
    python3 scripts/clock_sync_check.py             # default 0.5s threshold
    python3 scripts/clock_sync_check.py --max-ms 200

Returns exit 0 if drift acceptable, 1 otherwise.
"""
import argparse
import sys


def check(max_drift_s: float = 0.5, server: str = "pool.ntp.org") -> bool:
    try:
        import ntplib
    except ImportError:
        print("[clock_sync] ntplib missing — `pip install ntplib`", file=sys.stderr)
        return False
    c = ntplib.NTPClient()
    try:
        resp = c.request(server, version=3, timeout=3)
    except Exception as e:
        print(f"[clock_sync] NTP query failed ({server}): {e}", file=sys.stderr)
        return False
    drift_ms = resp.offset * 1000
    print(f"[clock_sync] drift={drift_ms:+.1f}ms vs {server}")
    return abs(resp.offset) <= max_drift_s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-ms", type=float, default=500, help="Max acceptable drift in ms")
    ap.add_argument("--server", default="pool.ntp.org")
    args = ap.parse_args()
    ok = check(max_drift_s=args.max_ms / 1000, server=args.server)
    if not ok:
        print(f"[clock_sync] DRIFT EXCEEDS {args.max_ms}ms — sync clock before sale (sudo sntp -sS time.apple.com)")
        sys.exit(1)
    print("[clock_sync] OK")


if __name__ == "__main__":
    main()
