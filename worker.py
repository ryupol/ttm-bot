import asyncio
import json
import os
import sys
from bot.flow import run_worker
from bot.notifier import Notifier
from bot.config_loader import load_concert, load_accounts, load_settings


if __name__ == "__main__":
    wid = int(sys.argv[1])
    concert_name = sys.argv[2]
    settings = load_settings()
    concert = load_concert(concert_name)
    accounts_data = load_accounts()
    accounts = {a["id"]: a for a in accounts_data["accounts"]}
    proxies = accounts_data.get("proxies", {})

    worker_spec = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
    account = accounts[worker_spec.get("account_id", 1)]
    proxy_config = proxies.get(worker_spec.get("proxy_id")) if worker_spec.get("proxy_id") else None

    tg_cfg = settings.get("telegram", {})
    tg_token = os.environ.get(tg_cfg.get("token_env", "TELEGRAM_TOKEN"))
    tg_chat = os.environ.get(tg_cfg.get("chat_id_env", "TELEGRAM_CHAT_ID"))
    notifier = Notifier(tg_token if tg_cfg.get("enabled") else None, tg_chat)

    asyncio.run(run_worker(
        worker_id=wid,
        account=account,
        concert=concert,
        worker_spec=worker_spec,
        proxy_config=proxy_config,
        notifier=notifier,
        settings=settings,
    ))
