"""Backward-compatible shim.

All logic has been split into focused modules:
    bot.browser           UA pool, launch-kwargs builder
    bot.logger            Timestamps, worker log, interaction logger
    bot.debug_tools       Akamai check, manual takeover, debug pause
    bot.session           Session check, login flow
    bot.timing            Sale-time countdown, buy-button watcher
    bot.notifier          Telegram notifier
    bot.config_loader     YAML + env-var config loaders
    bot.seat_picker       Python seat-pick algorithm (used in tests)
    bot.pages.classifier  classify_page, MAX_VISITS
    bot.pages.fixed       fixed.php handler + JS seat picker
    bot.pages.zones       zones.php handler
    bot.pages.verify      verify.php handler
    bot.pages.verify_condition  verify_condition.php handler
    bot.pages.queue       queue handler
    bot.pages.handlers    home/login/event/enroll/payment/error/unknown handlers
    bot.pages             HANDLERS registry, DONE sentinel
    bot.worker            run_worker

This file re-exports the public names that external code (orchestrator,
worker.py, tests) already imports from bot.flow.
"""
from bot.pages.classifier import classify_page, MAX_VISITS as _MAX_VISITS
from bot.worker import run_worker

# Legacy private name kept for backward compatibility (tests import it directly)
_classify_page = classify_page

__all__ = [
    "classify_page",
    "_classify_page",
    "_MAX_VISITS",
    "run_worker",
]
