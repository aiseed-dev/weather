# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""A source set to "none" sends nothing, even with saved locations."""
import socket

import httpx
import pytest
from flet.components.hooks.use_effect import EffectHook

from aiseed_weather.components import map_view, point_forecast_view
from aiseed_weather.models.point_location import Location, save_locations
from aiseed_weather.models.user_settings import UserSettings

from .render_component import render, texts


@pytest.fixture
def no_network(monkeypatch):
    """Every HTTP request and every connection fails, and is recorded."""
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise AssertionError("network used")

    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    return attempts


@pytest.fixture
def settings(tmp_path):
    save_locations(tmp_path, [Location.new("徳島", 34.0667, 134.5594)])
    return UserSettings(data_dir=str(tmp_path))


@pytest.mark.parametrize(
    "module, view, heading, key",
    [
        (point_forecast_view, "PointForecastView", "地点予報", "point_source"),
        (map_view, "MapView", "地図 (ECMWF)", "forecast_source"),
    ],
)
def test_disabled_view_only_explains(
    monkeypatch, no_network, settings, module, view, heading, key,
):
    def unexpected(*args, **kwargs):
        raise AssertionError("the disabled view started its work")

    if module is point_forecast_view:
        monkeypatch.setattr(module, "load_locations", unexpected)
    else:
        monkeypatch.setattr(module, "_scan_latest_cached_cycle", unexpected)

    # No page exists here, so scheduling a task would raise as well.
    controls, hooks = render(getattr(module, view), settings)

    shown = texts(controls)
    assert heading in shown
    assert any(key in line for line in shown)
    assert "設定ファイルを開く" in shown
    assert "気象庁のナウキャストと観測は、このまま使えます。" in shown
    assert not [h for h in hooks if isinstance(h, EffectHook)]
    assert no_network == []
