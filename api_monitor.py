"""Sanitized health events for the provider administration screen."""

from contextlib import contextmanager
import sqlite3


@contextmanager
def observe_provider(observer, operation, error_type):
    """Record outcomes without passing provider bodies, URLs, or credentials to storage."""
    result = {}
    try:
        yield result
    except error_type as error:
        code = getattr(error, "status_code", None)
        if observer is not None:
            state = "connected" if getattr(error, "provider_responded", False) else "limited" if code == 429 else "failed"
            _report(observer, operation, state, code, result)
        raise
    else:
        if observer is not None:
            _report(observer, operation, "connected", None, result)


def _report(observer, operation, state, code, result):
    try:
        observer(operation, state, code, result.get("quota"))
    except sqlite3.Error:
        # Telemetry must not stop data collection or scoring.
        pass
