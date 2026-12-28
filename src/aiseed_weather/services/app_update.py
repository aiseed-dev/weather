# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""Is there a newer app? Asked of GitHub only when the user presses the button.

Which release counts is the same as on the download page
(WeatherStatic/weatherlib/app_release.py): not a draft, tagged app-v*, with
a Windows zip, the most recently published one.
"""

from __future__ import annotations

import fnmatch
import logging
import re
from dataclasses import dataclass

import httpx

from aiseed_weather.services import usage_report

logger = logging.getLogger(__name__)

API = "https://api.github.com/repos/aiseed-dev/weather/releases?per_page=10"
_TAG_PREFIX = "app-v"
_ASSET = "AIseed-Weather-windows-*.zip"
_VERSION = re.compile(r"\d+(\.\d+)*")
_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class UpdateCheck:
    message: str
    newer: bool = False  # True: tell the user where to get it


def latest_version(releases: list) -> str | None:
    """The version of the release to use in GitHub's answer, or None."""
    usable = [
        r for r in releases
        if not r.get("draft")
        and str(r.get("tag_name", "")).startswith(_TAG_PREFIX)
        and any(
            fnmatch.fnmatch(str(a.get("name", "")), _ASSET)
            for a in r.get("assets", [])
        )
    ]
    if not usable:
        return None
    newest = max(usable, key=lambda r: str(r.get("published_at") or ""))
    return str(newest["tag_name"])[len(_TAG_PREFIX):]


def _numbers(version: str) -> tuple[int, ...] | None:
    """(0, 1, 10) for "0.1.10"; None for anything else (a run from source)."""
    if not _VERSION.fullmatch(version):
        return None
    return tuple(int(part) for part in version.split("."))


def compare(current: str, latest: str) -> UpdateCheck:
    mine, theirs = _numbers(current), _numbers(latest)
    if mine is None or theirs is None:
        return UpdateCheck(f"いちばん新しい版は {latest} です")
    if theirs > mine:
        return UpdateCheck(f"新しい版 {latest} があります", newer=True)
    return UpdateCheck("いちばん新しい版です")


def _failed(reason: str) -> UpdateCheck:
    return UpdateCheck(f"確かめられませんでした: {reason}")


async def check(
    current: str, *, client: httpx.AsyncClient | None = None,
) -> UpdateCheck:
    """Never raises: a failure is a line to show."""
    try:
        own_client = client is None
        client = client or httpx.AsyncClient()
        try:
            response = await client.get(
                API,
                headers={
                    "User-Agent": usage_report.user_agent(),
                    "Accept": "application/vnd.github+json",
                },
                timeout=_TIMEOUT_S,
            )
        finally:
            if own_client:
                await client.aclose()
        if not response.is_success:
            return _failed(f"HTTP {response.status_code}")
        latest = latest_version(response.json())
    except Exception as exc:
        logger.info("update check failed: %s: %s", type(exc).__name__, exc)
        return _failed(f"{type(exc).__name__}: {exc}")
    if latest is None:
        return _failed("配布版が見つかりません")
    return compare(current, latest)
