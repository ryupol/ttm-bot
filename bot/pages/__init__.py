"""Page handlers package.

Public interface:
    HANDLERS  — dict mapping page kind → async handler function
    DONE      — sentinel object signalling dispatch-loop exit
"""
from bot.pages.classifier import classify_page, MAX_VISITS
from bot.pages.fixed import handle_fixed
from bot.pages.zones import handle_zones, SoldOut
from bot.pages.verify_condition import handle_verify_condition
from bot.pages.verify import handle_verify
from bot.pages.queue import handle_queue
from bot.pages.handlers import (
    _DONE as DONE,
    handle_home,
    handle_login,
    handle_event,
    handle_enroll,
    handle_payment,
    handle_error,
    handle_unknown,
)

HANDLERS: dict = {
    "home":             handle_home,
    "login":            handle_login,
    "verify_condition": handle_verify_condition,
    "verify":           handle_verify,
    "queue":            handle_queue,
    "event":            handle_event,
    "zones":            handle_zones,
    "fixed":            handle_fixed,
    "enroll":           handle_enroll,
    "payment":          handle_payment,
    "error":            handle_error,
    "unknown":          handle_unknown,
}

__all__ = [
    "classify_page",
    "MAX_VISITS",
    "HANDLERS",
    "DONE",
    "SoldOut",
]
