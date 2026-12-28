# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""The update check (never reaches GitHub) and the release build's log file."""
import asyncio
import logging

import httpx
import pytest

from aiseed_weather.services import app_log, app_update, usage_report


def _release(tag, published, *, draft=False, asset=None):
    return {
        "tag_name": tag, "published_at": published, "draft": draft,
        "assets": [{"name": asset or f"AIseed-Weather-windows-{tag}.zip"}],
    }


def test_picks_the_newest_published_windows_release():
    releases = [
        _release("app-v0.1.1", "2026-10-18T00:00:00Z"),
        _release("app-v0.1.2", "2026-12-29T00:00:00Z"),
        _release("app-v0.9.0", "2026-12-30T00:00:00Z", draft=True),
        _release("data-v1", "2026-12-30T00:00:00Z"),
        _release("app-v0.8.0", "2026-12-30T00:00:00Z", asset="source.tar.gz"),
    ]
    assert app_update.latest_version(releases) == "0.1.2"
    assert app_update.latest_version([]) is None


@pytest.mark.parametrize("current, latest, message, newer", [
    ("0.1.2", "0.1.10", "新しい版 0.1.10 があります", True),
    ("0.1.2", "0.1.2", "いちばん新しい版です", False),
    ("0.2.0", "0.1.9", "いちばん新しい版です", False),
    ("0.0.0.dev0", "0.1.2", "いちばん新しい版は 0.1.2 です", False),
    ("0.0.0.dev0+abc1234", "0.1.2", "いちばん新しい版は 0.1.2 です", False),
])
def test_compares_versions_as_numbers(current, latest, message, newer):
    assert app_update.compare(current, latest) == app_update.UpdateCheck(message, newer)


def _check(handler):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await app_update.check("0.1.1", client=client)
    return asyncio.run(run())


def test_check_asks_with_the_honest_user_agent():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[_release("app-v0.1.3", "2027-01-01T00:00:00Z")])

    assert _check(handler).message == "新しい版 0.1.3 があります"
    assert str(seen[0].url) == app_update.API
    assert seen[0].headers["User-Agent"] == usage_report.user_agent()


def test_check_failures_are_one_line():
    def offline(request):
        raise httpx.ConnectError("no route")

    assert _check(offline).message == "確かめられませんでした: ConnectError: no route"
    assert _check(lambda r: httpx.Response(403)).message == "確かめられませんでした: HTTP 403"
    assert _check(lambda r: httpx.Response(200, json=[])).message.startswith(
        "確かめられませんでした: ",
    )


@pytest.fixture
def root_logger():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield root
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


def test_a_run_from_source_writes_no_log_file(tmp_path, monkeypatch, root_logger):
    monkeypatch.delenv(usage_report.BUILD_ENV, raising=False)
    monkeypatch.setattr(app_log, "log_path", lambda: tmp_path / "log" / "app.log")
    before = list(root_logger.handlers)
    assert app_log.setup() is None
    assert root_logger.handlers == before
    assert not (tmp_path / "log").exists()


def test_the_release_build_writes_the_log_file(tmp_path, monkeypatch, root_logger):
    monkeypatch.setenv(usage_report.BUILD_ENV, "release")
    path = tmp_path / "log" / "app.log"
    monkeypatch.setattr(app_log, "log_path", lambda: path)
    assert app_log.setup() == path
    logging.getLogger("t").error("読めませんでした")
    assert "読めませんでした" in path.read_text(encoding="utf-8")


def test_an_unwritable_log_does_not_stop_the_app(tmp_path, monkeypatch, root_logger):
    monkeypatch.setenv(usage_report.BUILD_ENV, "release")
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(app_log, "log_path", lambda: tmp_path / "file" / "app.log")
    assert app_log.setup() is None
