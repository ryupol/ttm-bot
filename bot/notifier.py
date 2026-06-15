from __future__ import annotations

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
        try:
            requests.post(
                self.TELEGRAM_API.format(token=self._token),
                json={"chat_id": self._chat_id, "text": message},
                timeout=5,
            )
        except Exception as e:
            print(f"[notify failed] {e} — message: {message}")

    def send_photo(self, image_path: str, caption: str = "") -> None:
        if not self._enabled:
            print(f"[notify photo] {caption} ({image_path})")
            return
        try:
            with open(image_path, "rb") as f:
                requests.post(
                    self.TELEGRAM_PHOTO_API.format(token=self._token),
                    data={"chat_id": self._chat_id, "caption": caption[:1024]},
                    files={"photo": f},
                    timeout=15,
                )
        except Exception as e:
            print(f"[notify photo failed] {e}")
