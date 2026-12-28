# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""The log file of the packaged app, so a user in trouble has something to show.

Only the release build writes it (a run from source has its terminal).
desktop/src/main.py calls ``setup`` before it loads the app, so a failure
to load is recorded too. Importing this module must stay cheap: the start
screen waits for it.
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from platformdirs import user_log_dir

logger = logging.getLogger(__name__)

# app.log and app.log.1, about 1 MB each.
_MAX_BYTES = 1_000_000
_BACKUPS = 1
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def log_path() -> Path:
    return Path(user_log_dir("aiseed-weather")) / "app.log"


def setup() -> Path | None:
    """Also write the log to ``log_path()``. Returns it, or None when this
    is not a release build or the file cannot be written."""
    from aiseed_weather.services.usage_report import build_kind

    if build_kind() != "release":
        return None
    # The app's own basicConfig does nothing once a handler exists, so the
    # console output it would have set up has to be set up here.
    logging.basicConfig(
        level=os.environ.get("AISEED_WEATHER_LOG", "INFO").upper(),
        stream=sys.stderr, format=_FORMAT,
    )
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path, maxBytes=_MAX_BYTES, backupCount=_BACKUPS, encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("The log file cannot be written: %s", exc)
        return None
    handler.setFormatter(logging.Formatter(_FORMAT))
    logging.getLogger().addHandler(handler)
    return path
