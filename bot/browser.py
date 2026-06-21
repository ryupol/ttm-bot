"""Per-worker UA pool and browser launch-kwargs builder."""
from __future__ import annotations

# Three plausible Chrome stable desktop UAs only.
# Akamai fingerprints UA against Sec-CH-UA + JS surface, so wild values backfire.
# Pick by worker_id % len(UA_POOL). Sec-CH-UA must match the major version.
UA_POOL = [
    {
        "ua": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
        ),
        "ch_ua": '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
        "platform": '"macOS"',
    },
    {
        "ua": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "ch_ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "platform": '"macOS"',
    },
    {
        "ua": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
        ),
        "ch_ua": '"Not A(Brand";v="8", "Chromium";v="132", "Google Chrome";v="132"',
        "platform": '"macOS"',
    },
]


def build_launch_kwargs(
    worker_id: int,
    data_dir: str,
    headless: bool,
    proxy: dict | None,
    browser_type_name: str,
    use_chrome_channel: bool,
    browser_override: str | None,
) -> dict:
    """Return kwargs dict for launch_persistent_context."""
    ua_variant = UA_POOL[worker_id % len(UA_POOL)]
    kwargs: dict = dict(
        user_data_dir=data_dir,
        headless=headless,
        no_viewport=True,
        proxy=proxy,
        locale="th-TH",
        timezone_id="Asia/Bangkok",
        user_agent=ua_variant["ua"],
        extra_http_headers={
            "Sec-CH-UA": ua_variant["ch_ua"],
            "Sec-CH-UA-Mobile": "?0",
            "Sec-CH-UA-Platform": ua_variant["platform"],
        },
    )
    # channel only valid for chromium; firefox/webkit reject it.
    # Default (no override): use system Chrome — better Akamai bypass.
    # Explicit "chromium" override: bundled Chromium, no channel.
    if browser_type_name == "chromium" and (use_chrome_channel or browser_override is None):
        kwargs["channel"] = "chrome"

    # Suppress Playwright/CDP automation signals that Akamai detects.
    # --disable-blink-features=AutomationControlled: removes navigator.webdriver=true
    # ignore_default_args removes --enable-automation banner + associated JS hooks.
    if browser_type_name == "chromium":
        kwargs["args"] = kwargs.get("args", []) + [
            "--disable-blink-features=AutomationControlled",
        ]
        kwargs["ignore_default_args"] = ["--enable-automation"]

    return kwargs
