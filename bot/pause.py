"""Anytime manual pause: type 'm' + Enter in terminal to pause worker mid-run.

Checkpoint is honored between pick attempts and between page dispatches —
not mid-JS since the browser round-trip can't be interrupted.
"""
from __future__ import annotations

import asyncio
import threading

from bot.debug_tools import DebugAbort, _get_tty
from bot.logger import ts


class PauseController:
    """Background stdin thread watches for 'm'; checkpoint() blocks until resolved."""

    def __init__(self, worker_id: int):
        self._worker_id = worker_id
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pause_requested: asyncio.Event | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._pause_requested = asyncio.Event()
        t = threading.Thread(target=self._stdin_listener, daemon=True, name=f"pause-w{self._worker_id}")
        t.start()
        print(f"{ts()} [worker {self._worker_id}] Pause listener started — type 'm' + Enter to pause")

    def _stdin_listener(self) -> None:
        while True:
            try:
                tty = _get_tty()
                if tty is None:
                    return
                line = tty.readline()
                if line.strip().lower() == "m":
                    if self._loop and self._pause_requested and not self._pause_requested.is_set():
                        self._loop.call_soon_threadsafe(self._pause_requested.set)
            except Exception:
                return

    async def checkpoint(
        self,
        page,
        worker_id: int,
        notifier,
        label: str,
    ) -> bool | None:
        """Returns None instantly when no pause active (hot path).
        When paused: blocks until user presses c/Enter (resume) or q (quit/DebugAbort).
        Returns True when resolved so callers can check `is not None`."""
        if self._pause_requested is None or not self._pause_requested.is_set():
            return None

        print(f"\n{'='*60}")
        print(f"{ts()} [PAUSED worker {worker_id}] at: {label}")
        print(f"  c / Enter = resume  |  q = quit worker")
        print(f"{'='*60}")

        if notifier:
            try:
                notifier.send(f"Worker {worker_id} PAUSED at: {label}. Type c to resume or q to quit.")
            except Exception:
                pass

        loop = asyncio.get_running_loop()

        def _read() -> str:
            tty = _get_tty()
            if tty is None:
                return "c"
            try:
                return tty.readline()
            except Exception:
                return "c"

        while True:
            choice = (await loop.run_in_executor(None, _read)).strip().lower()
            if choice in ("c", ""):
                self._pause_requested.clear()
                print(f"{ts()} [worker {worker_id}] Resuming...")
                return True
            if choice == "q":
                self._pause_requested.clear()
                raise DebugAbort("user quit via manual pause")
            print("  c / Enter = resume  |  q = quit worker")
