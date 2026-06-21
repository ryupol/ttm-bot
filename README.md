# TTM Concert Ticket Bot

Playwright-based multi-worker bot for Thai Ticket Major (thaiticketmajor.com). Run one terminal per worker, each targeting a separate account. Handles queue / verify / CAPTCHA flow, picks center seats automatically, and notifies via Telegram.

---

## 1. Quick Start

```bash
# Install Python deps
pip install -r requirements.txt

# Install Playwright browsers (patchright builds Chromium with Akamai bypass)
patchright install chromium

# Set up secrets
cp secrets/.env.example secrets/.env
# Edit secrets/.env with real credentials

# Day before sale — login each worker (stores cookie)
python3 orchestrator.py --worker 1 --login
python3 orchestrator.py --worker 2 --login

# Sale day — one terminal per worker
python3 orchestrator.py --concert pjung_1st_fancon --worker 1 --sale-time "2026-07-01 10:00"
python3 orchestrator.py --concert pjung_1st_fancon --worker 2 --sale-time "2026-07-01 10:00"
```

---

## 2. Recommended 2-Step Flow (Popular Concerts)

### Step 1 — Day before / morning of sale: Login + store cookie

```bash
python3 orchestrator.py --worker 1 --login
python3 orchestrator.py --worker 2 --login
python3 orchestrator.py --worker 3 --login
# ... repeat for each worker
```

What happens:
- Browser opens → pre-warms by browsing TTM pages (~30s) to age Akamai cookie
- Auto-login attempted (email + password from `secrets/.env`)
- If 403 / Turnstile blocked → prints manual login prompt → log in by hand → press Enter
- Session confirmed → terminal asks `Close browser and save cookie? [y/N]`
- Type `y` → browser closes → cookie saved to `bot_data/worker_N/`
- Telegram: `Worker N ✓ Cookie stored. Expires ~YYYY-MM-DD 00:00 Bangkok`

### Step 2 — Sale day: Booking

```bash
# Each worker in its own terminal
python3 orchestrator.py --concert pjung_1st_fancon --worker 1 --sale-time "2026-07-01 10:00"
python3 orchestrator.py --concert pjung_1st_fancon --worker 2 --sale-time "2026-07-01 10:00"
```

What happens:
- Detects cached cookie → skips login entirely
- Waits until T-60s → polls buy button every 300ms
- Proceeds through queue → verify → zones → seat pick → payment
- On success: Telegram notification shows **zone + seat numbers + citizen ID**

### Other useful commands

```bash
# Force fresh login (wipes bot_data, re-login from scratch)
python3 orchestrator.py --worker 1 --login --fresh

# Copy real Chrome cookies before login (strongest Akamai bypass)
python3 orchestrator.py --worker 1 --login --copy-profile

# Debug mode — pauses at each page, shows DevTools (use --skip-clock-check to bypass NTP check)
python3 orchestrator.py --concert pjung_1st_fancon --worker 1 --debug --skip-clock-check

# Dry-run timing rehearsal (simulates sale 90s in future)
python3 scripts/dry_run_timing.py --url https://www.thaiticketmajor.com/concert/pjung-1st-fancon.html

# Pre-warm session manually (browse TTM organically)
python3 scripts/prewarm_session.py --worker 1
```

---

## 3. `secrets/.env`

File: `secrets/.env`. Loaded automatically at startup — never committed to git.

```dotenv
ACCOUNT_1_EMAIL=you@example.com
ACCOUNT_1_PASS=yourpassword
ACCOUNT_1_CITIZEN_ID=1234567890123

ACCOUNT_2_EMAIL=friend@example.com
ACCOUNT_2_PASS=friendpassword
ACCOUNT_2_CITIZEN_ID=9876543210123

TELEGRAM_TOKEN=123456789:AAF...
TELEGRAM_CHAT_ID=987654321
```

| Variable | Purpose |
|---|---|
| `ACCOUNT_N_EMAIL` | TTM login email for account N |
| `ACCOUNT_N_PASS` | TTM login password for account N |
| `ACCOUNT_N_CITIZEN_ID` | Thai national ID (submitted to `verify.php`) |
| `TELEGRAM_TOKEN` | Bot token from BotFather |
| `TELEGRAM_CHAT_ID` | Your Telegram user/group ID — bot sends alerts + screenshots here |

---

## 4. `config/accounts.yaml`

Maps worker IDs to accounts. Multiple workers can share the same account (separate browser sessions).

```yaml
accounts:
  - id: 1
    email_env: ACCOUNT_1_EMAIL
    pass_env: ACCOUNT_1_PASS
    citizen_id_env: ACCOUNT_1_CITIZEN_ID
  - id: 2
    email_env: ACCOUNT_2_EMAIL
    pass_env: ACCOUNT_2_PASS
    citizen_id_env: ACCOUNT_2_CITIZEN_ID
  - id: 3          # same account as worker 2, separate browser session
    email_env: ACCOUNT_2_EMAIL
    pass_env: ACCOUNT_2_PASS
    citizen_id_env: ACCOUNT_2_CITIZEN_ID
  - id: 4
    email_env: ACCOUNT_1_EMAIL
    pass_env: ACCOUNT_1_PASS
    citizen_id_env: ACCOUNT_1_CITIZEN_ID
  - id: 5
    email_env: ACCOUNT_1_EMAIL
    pass_env: ACCOUNT_1_PASS
    citizen_id_env: ACCOUNT_1_CITIZEN_ID
  - id: 6
    email_env: ACCOUNT_2_EMAIL
    pass_env: ACCOUNT_2_PASS
    citizen_id_env: ACCOUNT_2_CITIZEN_ID
```

| Field | Description |
|---|---|
| `id` | Worker number passed to `--worker N` |
| `email_env` / `pass_env` | Name of env var holding credentials |
| `citizen_id_env` | Env var for Thai national ID (`verify.php` submission) |

---

## 5. `config/settings.yaml`

```yaml
base_url: https://www.thaiticketmajor.com
headless: false
manual_solve_timeout: 300
debug: false
captcha_ocr_enabled: true
captcha_max_attempts: 5
prewarm_ttm_pages: 5
telegram:
  enabled: true
  token_env: TELEGRAM_TOKEN
  chat_id_env: TELEGRAM_CHAT_ID
```

| Field | Description |
|---|---|
| `headless` | `false` = visible browser (recommended). `true` = headless. |
| `manual_solve_timeout` | Seconds to wait for human CAPTCHA/manual solve |
| `debug` | `true` (or `--debug` flag) pauses at each page |
| `captcha_ocr_enabled` | `true` = auto OCR-solve TTM captcha; `false` = manual only |
| `prewarm_ttm_pages` | Number of TTM pages to browse during pre-warm (default 5) |
| `telegram.enabled` | `true` = send Telegram alerts + screenshots |

---

## 6. Adding a Concert

**Step 1 — Create config**

```bash
cp config/concerts/pjung_1st_fancon.yaml config/concerts/my_concert_2026.yaml
```

**Step 2 — Edit required fields**

```yaml
# --- Required ---
event_url: https://www.thaiticketmajor.com/performance/my-concert.html
ticket_count: 4

# --- Optional ---
# sale_time: "2026-12-01 10:00"    # Asia/Bangkok. Omit if using --sale-time flag.
# zone_priority: ["B", "A"]        # preferred zones in order; empty = first available by seat count
```

`zone_priority` uses prefix matching: `"B"` matches `B1`, `B2`, `B3`.

**Step 3 — (Optional) seat strategy**

```yaml
seat_strategy:
  prefer_center: true          # seats closest to column midpoint (default: true)
  prefer_rows: [5, 6, 7]      # try these row numbers first
  avoid_rows: [1, 2]           # never pick these rows
```

---

## 7. CLI Reference

```bash
python3 orchestrator.py [options]
```

| Flag | Description |
|---|---|
| `--worker N` | Worker number (maps to account N in `accounts.yaml`) |
| `--concert NAME` | Concert config name (without `.yaml`). Required for booking. |
| `--login` | Login-only mode: pre-warm, login, store cookie, exit |
| `--sale-time "YYYY-MM-DD HH:MM"` | Sale time in Asia/Bangkok — bot waits until T-60s then polls |
| `--browser` | Override browser: `chrome` (recommended), `chromium`, `firefox`, `webkit` |
| `--debug` | Pause at each page for DevTools inspection |
| `--fresh` | Wipe `bot_data/worker_N/` before launch (forces re-login) |
| `--fresh-cooldown HOURS` | Warn if `bot_data/worker_N/` is younger than HOURS |
| `--skip-clock-check` | Skip NTP clock-drift check (booking mode only — login skips it automatically) |
| `--copy-profile` | Copy real Chrome cookies into `bot_data/worker_N/` before launch |

---

## 8. Telegram Notifications

Bot sends on:
- Worker login confirmed (cookie stored)
- Zone sold out → switching to next
- Manual takeover triggered (text + screenshot of stuck page)
- **Seats secured** — includes zone, seat numbers (row + col), and citizen ID

Example success message:
```
Worker 1 SEATS SECURED → PAYMENT!
Zone: B
Seats: Row C Seat 14, Row C Seat 15
*** CITIZEN ID: 1234567890123 — THIS PERSON MUST COLLECT THE TICKET ***
```

**Setup:**
1. `@BotFather` → `/newbot` → get token → `TELEGRAM_TOKEN` in `.env`
2. Send any message to your bot
3. Visit `https://api.telegram.org/bot<TOKEN>/getUpdates` → find `"chat":{"id":XXXX}` → `TELEGRAM_CHAT_ID`

```bash
# Test
curl "https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<CHAT_ID>&text=test"
```

---

## 9. How the Bot Works

Dispatch loop: after every navigation, classifies URL → calls matching handler.

| Page type | URL pattern | Handler action |
|---|---|---|
| `event` | `/performance/` | Find and click buy button |
| `verify_condition` | `verify_condition.php` | Click confirm/proceed button |
| `verify` | `verify.php` | Submit citizen ID from env var |
| `queue` | `/queue` | Hold position, watch for CAPTCHA |
| `zones` | `zones.php` | Open popup, read seat counts, click zone row |
| `fixed` | `fixed.php` | Pick center seats, confirm; retry up to 7× if seats taken |
| `payment` | `paymentall.php` | Notify Telegram with zone+seats, hold browser for manual payment |
| `error` | `error.php` | Log error code, navigate back to zones |
| `unknown` | anything else | Notify Telegram with screenshot, wait for manual fix |

**Seat selection within a zone:**
- Reads all available seats (`div.seatuncheck`)
- Sorts rows by distance from middle row (center-first when `prefer_center: true`)
- Finds best contiguous block of `ticket_count` seats closest to column midpoint
- If confirm fails (seats taken mid-click): unchecks, re-reads fresh availability, re-picks — up to 7 retries
- If zone fully exhausted: moves to next zone (re-opens popup for fresh counts)

---

## 10. Debug Mode

```bash
python3 orchestrator.py --concert my_concert_2026 --worker 1 --debug --skip-clock-check
# --skip-clock-check bypasses NTP drift check — useful when testing offline or clock sync unavailable
```

At each page pause:
- `c` — continue to next step
- `d` — re-dump screenshot + HTML
- `q` — abort worker

Screenshots and HTML dumps saved to `debug_screenshots/` on every page transition.

---

## 11. Project Layout

```
bot/
  browser.py           UA pool + launch-kwargs builder
  captcha.py           Anti-bot captcha detection, Turnstile pause, OCR solve
  config_loader.py     YAML + env-var config loaders
  debug_tools.py       Akamai challenge check, manual takeover, debug pause
  flow.py              Backward-compat shim (re-exports classify_page, run_worker)
  logger.py            Timestamps, per-worker log file, interaction-logger JS
  notifier.py          Telegram notifications
  pause.py             Manual pause controller ('m' key in terminal)
  seat_picker.py       Python seat-pick algorithm (used in unit tests)
  session.py           Session check + login flow (auto + manual fallback)
  timing.py            Sale-time countdown, buy-button poll loop
  worker.py            run_worker + run_login_worker
  pages/
    __init__.py        HANDLERS registry + re-exports (DONE, SoldOut)
    classifier.py      classify_page() + MAX_VISITS limits
    event.py           Event page: find_offline_buy_button, click_buy_button
    fixed.py           fixed.php: in-browser JS seat picker + confirm
    handlers.py        home / login / event / enroll / payment / error / unknown
    queue.py           Queue hold + CAPTCHA pause
    verify.py          verify.php — citizen-ID submit
    verify_condition.py  verify_condition.php — round select + T&C confirm
    zones.py           zones.php — popup open, zone click

config/
  settings.yaml        Global settings (browser, headless, Telegram, etc.)
  accounts.yaml        Worker-to-account mapping, env-var references
  concerts/            Per-event config (URL, ticket count, zones, seat strategy)

scripts/
  clock_sync_check.py  NTP drift check
  dry_run_timing.py    Pre-sale timing dry run
  prewarm_session.py   Warm up bot_data cookies before sale

tests/                 Pytest unit tests
orchestrator.py        CLI entry point (one process per terminal)
worker.py              Legacy single-worker entry point
```

---

## 12. Running Tests

```bash
python -m pytest tests/ -v
```

---

## ⚠️ Single-IP Risk

Running 3+ workers from one residential IP is the biggest failure mode on a popular sale day. Akamai correlates by IP — all workers die at once if flagged.

- 1–2 workers from home IP: acceptable
- 3+ workers: use residential rotating proxies (one per worker)

**Pre-warm before sale (run 1+ hour before):**

```bash
python3 scripts/prewarm_session.py --worker 1
python3 scripts/prewarm_session.py --worker 2
```

**Clock sync check (run before sale):**

```bash
python3 scripts/clock_sync_check.py
```
