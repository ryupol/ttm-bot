# TTM Concert Ticket Bot

Playwright-based multi-worker bot for Thai Ticket Major (thaiticketmajor.com). Fires multiple browser workers simultaneously at sale open, handles queue/verify/CAPTCHA flow, picks center seats automatically, and notifies via Telegram.

---

## 1. Quick Start

```bash
# Install Python deps
pip install -r requirements.txt

# Install Playwright browsers (patchright builds Chromium with Akamai bypass)
patchright install chromium

# Set up secrets
cp secrets/.env.example secrets/.env   # or create manually — see section 2
# Edit secrets/.env with real credentials

# Run (prompts for zone choice at startup)
python orchestrator.py --concert once_again_2026 --mode minimum --browser chrome
```

---

## 2. `secrets/.env`

File: `secrets/.env`. Loaded automatically at startup — never committed to git.

```dotenv
ACCOUNT_1_EMAIL=you@example.com
ACCOUNT_1_PASS=yourpassword

ACCOUNT_2_EMAIL=friend@example.com
ACCOUNT_2_PASS=friendpassword

TELEGRAM_TOKEN=123456789:AAF...
TELEGRAM_CHAT_ID=987654321
```

| Variable | Purpose |
|---|---|
| `ACCOUNT_1_EMAIL` | TTM login email for account 1 |
| `ACCOUNT_1_PASS` | TTM login password for account 1 |
| `TELEGRAM_TOKEN` | Bot token from BotFather |
| `TELEGRAM_CHAT_ID` | Your Telegram user/group ID — bot sends alerts + screenshots here |

Credentials are referenced by name in `config/accounts.yaml` (`email_env`, `pass_env`) so adding more accounts doesn't change the env key schema.

---

## 3. `config/accounts.yaml`

```yaml
accounts:
  - id: 1
    email_env: ACCOUNT_1_EMAIL
    pass_env: ACCOUNT_1_PASS
    citizen_id_env: ACCOUNT_1_CITIZEN_ID   # optional; random Thai ID generated if omitted
    proxy_id: null
  - id: 2
    email_env: ACCOUNT_2_EMAIL
    pass_env: ACCOUNT_2_PASS
    proxy_id: astrill_th

proxies:
  astrill_th:
    type: http
    host: 127.0.0.1
    port: 8080
```

| Field | Description |
|---|---|
| `id` | Integer key referenced by mode worker specs |
| `email_env` / `pass_env` | Name of env var holding credentials |
| `citizen_id_env` | Env var for Thai national ID (submitted to `verify.php`). If omitted, a random valid ID is generated. |
| `proxy_id` | `null` = home network. Named key = look up in `proxies:` block. |

---

## 4. `config/settings.yaml`

```yaml
mode: friend
manual_solve_timeout: 300
debug: false
headless: false
base_url: https://www.thaiticketmajor.com
telegram:
  enabled: true
  token_env: TELEGRAM_TOKEN
  chat_id_env: TELEGRAM_CHAT_ID
```

| Field | Description |
|---|---|
| `mode` | Default run mode when `--mode` not passed (`minimum`, `friend`, `paranoid`) |
| `manual_solve_timeout` | Seconds to wait for human CAPTCHA/manual solve before timeout |
| `debug` | `true` (or `--debug` flag) pauses at each page for DevTools inspection |
| `headless` | `false` = visible browser (recommended). `true` = headless. |
| `telegram.enabled` | `true` = send Telegram text + screenshot on stuck. `false` = stdout only. |

---

## 5. Adding a Concert

**Step 1 — Create config**

```bash
cp config/concerts/example_concert.yaml config/concerts/my_concert_2026.yaml
```

**Step 2 — Minimal required fields**

```yaml
# --- Required ---
event_url: https://www.thaiticketmajor.com/performance/my-concert.html
ticket_count: 4

# --- Optional ---
# sale_time: "2026-12-01 10:00"    # Asia/Bangkok. Uncomment to make bot wait until this time.
# zone_priority: ["B", "A"]        # preferred zones in order; leave empty = pick first available by seat count
```

`zone_priority` uses prefix matching: `"B"` matches `B1`, `B2`, `B3`. Leave empty to let the bot pick the zone with the most available seats.

**Step 3 — (Optional) seat strategy**

```yaml
seat_strategy:
  prefer_center: true          # pick seats closest to column midpoint (default: true)
  prefer_rows: [5, 6, 7]      # try these row numbers first
  avoid_rows: [1, 2]           # never pick these rows
```

With `prefer_center: true`, the bot also picks the **middle row** first (not row A). Rows are sorted by distance from the center row of the available set.

---

## 6. Run Modes

| Mode | Workers | Use case |
|---|---|---|
| `minimum` | 1 | Testing, dry runs |
| `friend` | 2 | Two accounts in parallel |
| `paranoid` | Custom | Max parallel attempts |

**Run command**

```bash
python orchestrator.py --concert my_concert_2026 --mode friend --browser chrome
```

**CLI flags**

| Flag | Description |
|---|---|
| `--concert` | Concert config name (without `.yaml`) |
| `--mode` | Run mode: `minimum`, `friend`, `paranoid` |
| `--browser` | Override browser: `chrome` (system Chrome, recommended), `chromium`, `firefox`, `webkit` |
| `--debug` | Pause at each page for DevTools inspection |
| `--sale-time` | Override sale time: `"2026-12-01 10:00"` Asia/Bangkok |
| `--fresh` | Wipe `bot_data/worker_*/` before launch (forces re-login). Bot auto-pauses for manual login if auto fails. |

**Zone prompt at startup**

```
Zones in config order: C, B, A
Bot picks seats from CENTER of chosen zone, expands outward if needed.
Enter your preferred zone (or press Enter to use config order):
```

Type a zone letter (e.g. `C`) to try that zone first. Press Enter to use config order. Zone selection reads live seat counts from the "ที่นั่งว่าง" popup — only zones with available seats are tried.

---

## 7. How the Bot Works

The bot uses a **page-dispatch loop**: after every navigation it classifies the current URL and calls the matching handler.

| Page type | URL pattern | Handler action |
|---|---|---|
| `event` | `performance/` | Find and click buy button |
| `verify_condition` | `verify_condition.php` | Click confirm/proceed button |
| `verify` | `verify.php` | Submit random Thai ID |
| `queue` | `/queue` | Hold position, watch for CAPTCHA |
| `zones` | `zones.php` | Open popup, read seat counts, click zone row |
| `fixed` | `fixed.php` | Pick center seats, confirm; retry up to 5× if seats taken mid-click |
| `payment` | `paymentall.php` | Notify Telegram, hold browser for manual payment |
| `error` | `error.php` | Log error code, navigate back to zones |
| `unknown` | anything else | Notify Telegram with screenshot, wait for manual fix |

**Seat selection within a zone:**
- Reads all available seats (`div.seatuncheck`)
- Sorts rows by distance from middle row (center-first when `prefer_center: true`)
- Finds best contiguous block of `ticket_count` seats closest to column midpoint
- If confirm fails (seats taken by someone else mid-click): unchecks, re-reads fresh availability, re-picks — up to 5 retries
- If zone fully exhausted: moves to next zone (re-opens popup for fresh counts)
- Getting fewer than `ticket_count` but ≥ 1 is acceptable — proceeds to payment

---

## 8. Debug Mode

```bash
python orchestrator.py --concert my_concert_2026 --mode minimum --debug
```

At each page pause, press:
- `c` — continue to next step
- `d` — re-dump screenshot + HTML
- `q` — abort worker

Screenshots and HTML dumps saved to `debug_screenshots/` on every page transition (even without `--debug`).

---

## 9. Telegram Notifications

Bot sends on:
- Worker start
- Zone sold out → switching to next
- Manual takeover triggered (text + screenshot of stuck page)
- Payment page reached

**Setup:**
1. `@BotFather` → `/newbot` → get token → `TELEGRAM_TOKEN` in `.env`
2. Send any message to your bot
3. Visit `https://api.telegram.org/bot<TOKEN>/getUpdates` → find `"chat":{"id":XXXX}` → `TELEGRAM_CHAT_ID`

```bash
# Test
curl "https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<CHAT_ID>&text=test"
```

---

## 10. Running Tests

```bash
python -m pytest tests/ -v
```

| Test file | Covers |
|---|---|
| `test_seat_picker.py` | Center-row selection, center-column selection, contiguous runs, fallback to fewer seats, avoid/prefer rows |
| `test_notifier.py` | `send()` API call, `send_photo()` API call, disabled mode, network failure resilience, caption truncation |
| `test_flow_classify.py` | `_classify_page()` for all URL patterns including `verify_condition`, `error`, ordering edge cases |
| `test_config_loader.py` | Concert/mode/account YAML loading with env var resolution |
| `test_selectors.py` | Selector resolution and template substitution |
