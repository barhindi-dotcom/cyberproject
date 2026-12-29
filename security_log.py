"""Record security events as bounded JSON lines without sensitive payloads."""

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from load_limits import RateLimiter


class SecurityLog:
    def __init__(self, path):
        self._logger = logging.Logger("fantasy-security")
        self._handler = RotatingFileHandler(
            path, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8"
        )
        self._handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(self._handler)
        # A flood of rejected connections must not become a flood of disk writes.
        self._connection_events = RateLimiter(burst=10, per_second=2)

    def record(self, event, *, source_ip=None, username=None, user_id=None, details=None):
        if event in ("source_connection_limit", "server_connection_limit"):
            if not self._connection_events.allow(event):
                return
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
        }
        if source_ip is not None:
            entry["source_ip"] = source_ip
        if username is not None:
            entry["username"] = username
        if user_id is not None:
            entry["user_id"] = user_id
        if details is not None:
            entry["details"] = details
        self._logger.info(json.dumps(entry))

    def close(self):
        self._logger.removeHandler(self._handler)
        self._handler.close()
