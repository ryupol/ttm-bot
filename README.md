# TTM Concert Ticket Bot

Playwright-based multi-worker bot for Thai Ticket Major (thaiticketmajor.com). Fires multiple browser workers simultaneously at sale open, handles queue/verify/CAPTCHA flow, notifies via Telegram.

---

## 1. Quick Start

```bash
# Install Python deps
pip install -r requirements.txt

# Install Playwright browsers
playwright install chromium firefox webkit

# Set up secrets
cp secrets/.env.example secrets/.env   # or create from scratch — see section 2
# Edit secrets/.env with real credentials

# Run (will prompt for zone choice)
python orchestrator.py --concert wu_destiny_2026 --mode friend
```

---

## 2. `secrets/.env`

File location: `secrets/.env`. Loaded automatically at startup — never committed.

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
| `ACCOUNT_2_EMAIL` | TTM login email for account 2 |
| `ACCOUNT_2_PASS` | TTM login password for account 2 |
| `TELEGRAM_TOKEN` | Bot token from BotFather (see section 9) |
| `TELEGRAM_CHAT_ID` | Your Telegram user/group ID — bot sends alerts here |

Credentials are referenced by name in `config/accounts.yaml` (`email_env`, `pass_env`) so adding more accounts does not require touching the env keys schema.

---

## 3. `config/accounts.yaml`

```yaml
accounts:
  - id: 1
    email_env: ACCOUNT_1_EMAIL
    pass_env: ACCOUNT_1_PASS
    citizen_id: "1234567890121"
    proxy_id: null
  - id: 2
    email_env: ACCOUNT_2_EMAIL
    pass_env: ACCOUNT_2_PASS
    citizen_id: "9876543210983"
    proxy_id: astrill_th

proxies:
  astrill_th:
    type: http
    host: 127.0.0.1
    port: 8080
```

**Field reference**

| Field | Description |
|---|---|
| `id` | Integer key referenced by mode worker specs |
| `email_env` / `pass_env` | Name of env var holding credentials (from `secrets/.env`) |
| `citizen_id` | 13-digit Thai national ID. Submitted to `verify.php` during queue identity check. Must be valid and match the TTM account. |
| `proxy_id` | `null` = use host machine's network (home WiFi). Named key (e.g. `astrill_th`) = look up proxy in `proxies:` block below. |

**Adding more accounts**

1. Add env vars to `secrets/.env`: `ACCOUNT_3_EMAIL`, `ACCOUNT_3_PASS`
2. Add entry under `accounts:` in `accounts.yaml` with `id: 3`, correct `citizen_id`, `proxy_id`
3. Reference `account_id: 3` in the desired mode yaml under `config/modes/`

---

## 4. `config/settings.yaml`

```yaml
mode: friend
manual_solve_timeout: 300
click_delay_min_ms: 50
click_delay_max_ms: 300
debug: false
telegram:
  enabled: true
  token_env: TELEGRAM_TOKEN
  chat_id_env: TELEGRAM_CHAT_ID
```

| Field | Description |
|---|---|
| `mode` | Default run mode when `--mode` is not passed on CLI (`minimum`, `friend`, or `paranoid`) |
| `manual_solve_timeout` | Seconds to wait for human to solve CAPTCHA before worker gives up. 300 = 5 minutes. |
| `debug` | `false` in production. `true` (or `--debug` flag) pauses Playwright at each key page for DevTools inspection. |
| `click_delay_min_ms` / `click_delay_max_ms` | Random delay range between clicks to mimic human timing. |
| `telegram.enabled` | `true` = send Telegram notifications. `false` = print to stdout only. |

---

## 5. Run Modes

Modes are defined in `config/modes/<name>.yaml`. Each worker gets one browser process.

| Mode | Workers | Browsers | IPs | Use case |
|---|---|---|---|---|
| `minimum` | 1 | Chromium | 1 (home) | Test selectors, dry run |
| `friend` | 3 | Chromium + Firefox + WebKit | 2 (home + Astrill VPN) | Standard real run with 2 accounts |
| `paranoid` | 5 | Chromium×2 + Firefox×2 + WebKit | 3 (home + VPN combinations) | Maximum parallel attempts, 2 accounts, mobile UA variant |

**friend** uses `account_id 1` on Chromium+Firefox (home IP) and `account_id 2` on WebKit via `astrill_th`.

**paranoid** adds two extra workers: worker 4 uses account 2 on Chromium mobile (home IP), worker 5 uses account 1 on Firefox via Astrill.

---

## 6. Adding a New Concert

**Step 1 — Copy example config**

```bash
cp config/concerts/example_concert.yaml config/concerts/my_concert_2026.yaml
```

**Step 2 — Fill in event fields**

```yaml
event_url: https://www.thaiticketmajor.com/performance/my-concert.html
performance_id: 590          # from TTM URL: /concert/<performance_id>/
round_id: 81775              # from round selector on event page
sale_start: "2026-12-01T10:00:00+07:00"   # ISO-8601, Bangkok time (+07:00)
ticket_count: 4
```

`performance_id` and `round_id` appear in the URL on the TTM event page once you click through to a specific round.

**Step 3 — Set zone priority**

```yaml
zone_priority: ["B2", "B1", "A2", "A1"]
```

Zone names must exactly match what appears in the URL on `zones.php` (e.g. `?zone=B2`). Open the event page in a browser, navigate to the seat map, hover zone links — the `zone=` query param value is the name to use.

**Step 4 — Configure seat strategy**

```yaml
seat_strategy:
  prefer_rows: [5, 6, 7, 8, 9, 10]   # rows tried first
  avoid_rows: [1, 2]                  # never pick these rows
  prefer_center: true                 # prefer seats closest to column midpoint
```

**Step 5 — Verify selectors with `--debug`**

```bash
python orchestrator.py --concert my_concert_2026 --mode minimum --debug
```

At each pause, open DevTools Console and run `document.querySelector(...)` to verify:

| Selector | What to check |
|---|---|
| `zone_link` | `a[href*='zone={zone}']` — each zone link must contain `zone=ZONENAME` in href |
| `seat_btn` | `td.seat-available` — available seat cells; class name may differ per event |
| `add_to_cart` | `button[type='submit']` — the final "add to cart" button on seat confirmation |

Update `selectors:` in the concert yaml with corrected values before running for real.

---

## 7. Running the Bot

**Find real selectors (safe, no purchase)**

```bash
python orchestrator.py --concert wu_destiny_2026 --mode minimum --debug
```

Runs 1 worker with browser visible, pauses at each page. No sale-speed pressure. Use to validate all selectors before sale day.

**Real run**

```bash
python orchestrator.py --concert wu_destiny_2026 --mode friend
```

Fires 3 parallel workers at sale open time. Workers sleep until `sale_start`, then hit the site simultaneously.

**Zone prompt**

At startup the bot prints:

```
Zones in config order: A, B, C
Bot picks seats from CENTER of chosen zone, expands outward if needed.
Enter your preferred zone (or press Enter to use config order):
```

- Type a zone name (e.g. `A`) to try that zone first across all workers.
- Press Enter to use the `zone_priority` order from the concert yaml.
- If the entered zone is not in config, falls back to config order.

Center-seat preference: within the chosen zone, `prefer_center: true` sorts available seats by distance from the column midpoint, so block-center seats are attempted first.

---

## 8. Debug Mode

Pass `--debug` or set `debug: true` in `settings.yaml`. Forces `headless: false`.

Workers pause at these points:

| Pause point | What to inspect |
|---|---|
| After login page load | Check if login form selectors match; look for bot-detection banners |
| After queue entry | Confirm queue position element exists; note queue URL pattern |
| On `verify.php` | Check CAPTCHA type (`img.captcha` vs reCAPTCHA iframe vs puzzle slider); verify `citizen_id` field name |
| On zone map (`zones.php`) | Right-click zone links → Copy → inspect `href` for `zone=` param value |
| On seat map | Inspect available seat cells — confirm CSS class for `seat_btn` selector |
| Before cart submit | Verify `add_to_cart` button selector; check qty select name |

Each pause prints a message to stdout. Press Enter in the terminal to continue to the next step.

---

## 9. Telegram Setup

**Create bot and get token**

1. Open Telegram, search `@BotFather`
2. Send `/newbot` — follow prompts, get token like `123456789:AAF...`
3. Paste token as `TELEGRAM_TOKEN` in `secrets/.env`

**Get your chat ID**

1. Send any message to your new bot
2. Open in browser:
   ```
   https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates
   ```
3. Find `"chat":{"id":XXXXXXXXX}` in the JSON response — that number is your `TELEGRAM_CHAT_ID`
4. Paste it as `TELEGRAM_CHAT_ID` in `secrets/.env`

**Test**

```bash
curl "https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<CHAT_ID>&text=test"
```

Should return `"ok":true` and deliver a message to your Telegram.

Enable in settings:

```yaml
telegram:
  enabled: true
```

Bot sends notifications on: worker start, successful cart add, checkout URL, errors, and final completion.
