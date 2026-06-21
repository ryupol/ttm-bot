from __future__ import annotations

import time

import requests
from typing import Optional


class Notifier:
    TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
    TELEGRAM_PHOTO_API = "https://api.telegram.org/bot{token}/sendPhoto"

    def __init__(self, token: Optional[str], chat_id: Optional[str]):
        self._token = token
        self._chat_id = chat_id
        self._enabled = bool(token and chat_id)

    def send(self, message: str) -> None:
        if not self._enabled:
            print(f"[notify] {message}")
            return
        url = self.TELEGRAM_API.format(token=self._token)
        payload = {"chat_id": self._chat_id, "text": message}
        for attempt in (1, 2):
            try:
                requests.post(url, json=payload, timeout=5)
                return
            except requests.RequestException as e:
                print(f"[notify retry {attempt}] {e}")
                if attempt == 1:
                    time.sleep(1.0)
            except Exception as e:
                print(f"[notify failed] {e} — message: {message}")
                return
        print(f"[notify failed after retry] message: {message}")

    def send_photo(self, image_path: str, caption: str = "") -> None:
        if not self._enabled:
            print(f"[notify photo] {caption} ({image_path})")
            return
        url = self.TELEGRAM_PHOTO_API.format(token=self._token)
        data = {"chat_id": self._chat_id, "caption": caption[:1024]}
        for attempt in (1, 2):
            try:
                with open(image_path, "rb") as f:
                    requests.post(url, data=data, files={"photo": f}, timeout=15)
                return
            except requests.RequestException as e:
                print(f"[notify photo retry {attempt}] {e}")
                if attempt == 1:
                    time.sleep(1.0)
            except Exception as e:
                print(f"[notify photo failed] {e}")
                return
        print(f"[notify photo failed after retry] {image_path}")
