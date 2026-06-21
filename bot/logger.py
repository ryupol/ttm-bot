"""Worker timing log + interaction-logger JS injection."""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional, TextIO

from patchright.async_api import Page


# ---------------------------------------------------------------------------
# Timestamp helper
# ---------------------------------------------------------------------------

def ts() -> str:
    """HH:MM:SS.mmm timestamp string."""
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


# ---------------------------------------------------------------------------
# Per-worker timing log
# ---------------------------------------------------------------------------

_WORKER_LOG_FILE: dict[int, TextIO] = {}


def open_worker_log(worker_id: int, concert_name: str) -> Optional[TextIO]:
    try:
        logs_dir = Path("logs")
        logs_dir.mkdir(exist_ok=True)
        slug = concert_name.replace("/", "_").replace(" ", "_")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = logs_dir / f"worker_{worker_id}_{slug}_{stamp}.log"
        f = open(path, "a", buffering=1)  # line-buffered
        _WORKER_LOG_FILE[worker_id] = f
        f.write(f"# worker={worker_id} concert={concert_name} started={stamp}\n")
        print(f"{ts()} [worker {worker_id}] Timing log: {path}")
        return f
    except Exception as e:
        print(f"{ts()} [worker {worker_id}] Could not open timing log: {e}")
        return None


def close_worker_log(worker_id: int) -> None:
    f = _WORKER_LOG_FILE.pop(worker_id, None)
    if f:
        try:
            f.close()
        except Exception:
            pass


def log_event(worker_id: int, event: str, **fields) -> None:
    """Print and append named event to per-worker timing log."""
    parts = [datetime.now().isoformat(timespec="milliseconds"), f"event={event}"]
    for k, v in fields.items():
        parts.append(f"{k}={v}")
    line = " ".join(parts)
    print(f"{ts()} [worker {worker_id}] EVENT {event} " + " ".join(f"{k}={v}" for k, v in fields.items()))
    f = _WORKER_LOG_FILE.get(worker_id)
    if f:
        try:
            f.write(line + "\n")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Browser interaction logger (injected into page JS)
# ---------------------------------------------------------------------------

_JS_INTERACTION_LOGGER = """
() => {
    if (window.__ttm_listeners_added) return;
    window.__ttm_listeners_added = true;
    const log = (msg) => {
        try { if (window.__ttm_log) window.__ttm_log(msg); } catch(e) {}
    };
    const describe = (el) => {
        if (!el || !el.tagName) return '?';
        const tag = el.tagName;
        const id = el.id ? '#'+el.id : '';
        const cls = el.className && typeof el.className === 'string'
            ? '.'+el.className.trim().replace(/\\s+/g,'.') : '';
        const text = (el.innerText || el.value || el.alt || el.title || '')
            .toString().trim().slice(0, 60);
        const dataAttrs = [...(el.attributes||[])]
            .filter(a=>a.name.startsWith('data-'))
            .map(a=>a.name+'='+a.value).join(',');
        return tag + id + cls + (dataAttrs?'['+dataAttrs+']':'') + ' "' + text + '"';
    };
    ['click','mousedown','pointerdown'].forEach(ev => {
        document.addEventListener(ev, e => log(ev+' '+describe(e.target)), true);
    });
    document.addEventListener('change', e => {
        const el = e.target;
        const name = el.name ? '[name='+el.name+']' : '';
        const val = (el.value || '').slice(0, 40);
        log('change ' + el.tagName + name + ' = "' + val + '"');
    }, true);
    log('listeners_attached on ' + location.href);
}
"""

_LOGGER_INJECTED: set[int] = set()
_LOGGER_KIND: dict[int, str] = {}  # page_id -> current page kind


async def inject_interaction_logger(page: Page, worker_id: int, page_kind: str = "?") -> None:
    page_id = id(page)
    _LOGGER_KIND[page_id] = page_kind
    if page_id not in _LOGGER_INJECTED:
        def _emit(msg: str) -> None:
            kind = _LOGGER_KIND.get(page_id, "?")
            print(f"{ts()} [DEBUG worker {worker_id} {kind}] USER: {msg}")
        try:
            await page.expose_function("__ttm_log", _emit)
            await page.add_init_script(_JS_INTERACTION_LOGGER)
            _LOGGER_INJECTED.add(page_id)
            print(f"{ts()} [DEBUG worker {worker_id}] interaction logger registered")
        except Exception as e:
            print(f"{ts()} [DEBUG worker {worker_id}] expose_function failed: {e}")
    try:
        await page.main_frame.evaluate(_JS_INTERACTION_LOGGER)
    except Exception:
        pass
