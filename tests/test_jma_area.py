# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""Which forecast area a point falls in. No request reaches JMA."""
import asyncio
import json

import httpx
import pytest

from aiseed_weather.services.jma_amedas_service import AmedasStation, haversine_km
from aiseed_weather.services.jma_forecast_service import JmaForecastService

# Part of jma.go.jp/bosai/forecast/const/forecast_area.json (2026-12-28).
FORECAST_AREA = {
    "110000": [
        {"class10": "110010", "amedas": ["43241"], "class20": "1110000"},
    ],
    "130000": [
        {"class10": "130010", "amedas": ["44132"], "class20": "1310100"},
        {"class10": "130040", "amedas": ["44301"], "class20": "1342100"},
    ],
    "340000": [
        {"class10": "340010", "amedas": ["67437", "67511", "67401"], "class20": "3410100"},
        {"class10": "340020", "amedas": ["67116"], "class20": "3421000"},
    ],
    "360000": [
        {"class10": "360010", "amedas": ["71106", "71066"], "class20": "3620100"},
        {"class10": "360020", "amedas": ["71266"], "class20": "3638700"},
    ],
    "380000": [
        {"class10": "380020", "amedas": ["73136", "73141"], "class20": "3820500"},
    ],
}
# (name, latitude, longitude) from the AMeDAS station table.
STATIONS = {
    "43241": ("さいたま", 35.875, 139.5867),
    "44116": ("府中", 35.6833, 139.4833),
    "44132": ("東京", 35.6917, 139.75),
    "44301": ("父島", 27.0917, 142.19),
    "44316": ("母島", 26.635, 142.1617),
    "67116": ("庄原", 34.86, 133.0233),
    "67326": ("府中", 34.5617, 133.2317),
    "67401": ("福山", 34.4467, 133.2467),
    "67437": ("広島", 34.3983, 132.4617),
    "67471": ("生口島", 34.2783, 133.1233),
    "67511": ("呉", 34.24, 132.55),
    "71066": ("池田", 34.0233, 133.795),
    "71106": ("徳島", 34.0667, 134.5733),
    "71266": ("日和佐", 33.7317, 134.5383),
    "73141": ("新居浜", 33.9367, 133.3383),
}


def _stations(extra=()):
    table = {**STATIONS, **dict(extra)}
    return {
        sid: AmedasStation(sid, "", name, lat, lon, 0.0, "A")
        for sid, (name, lat, lon) in table.items()
    }


@pytest.fixture
def service(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)
    svc = JmaForecastService(data_dir=tmp_path)
    # Both tables are read from the 30-day disk cache.
    (tmp_path / "jma" / "forecast" / "forecast_area.json").write_text(
        json.dumps(FORECAST_AREA), encoding="utf-8",
    )
    (tmp_path / "jma" / "forecast" / "area.json").write_text(
        json.dumps({
            "offices": {"360000": {"name": "徳島県"}},
            "class10s": {"360020": {"name": "南部", "parent": "360000"}},
        }),
        encoding="utf-8",
    )
    return svc


def _resolve(service, latitude, longitude, stations=None):
    return asyncio.run(
        service.resolve_area(latitude, longitude, stations or _stations()),
    )


@pytest.mark.parametrize("latitude, longitude, office, class10", [
    (34.0667, 134.5733, "360000", "360010"),  # 徳島
    (33.7317, 134.5383, "360000", "360020"),  # 日和佐
    (35.6833, 139.4833, "130000", "130010"),  # 府中（東京）
    (34.409, 133.205, "340000", "340010"),    # 尾道
    (26.635, 142.1617, "130000", "130040"),   # 母島
])
def test_resolves_the_area(service, latitude, longitude, office, class10):
    found = _resolve(service, latitude, longitude)
    assert (found.office_code, found.class10_code) == (office, class10)


def test_names_and_distance_are_those_of_the_chosen_representative(service):
    found = _resolve(service, 33.7317, 134.5383)
    assert (found.office_name, found.class10_name) == ("徳島県", "南部")
    assert found.distance_km == pytest.approx(0.0)


def test_a_nearer_representative_across_the_prefecture_border_does_not_win(service):
    fuchu = (35.6833, 139.4833)
    saitama, tokyo = STATIONS["43241"], STATIONS["44132"]
    assert haversine_km(*fuchu, *saitama[1:]) < haversine_km(*fuchu, *tokyo[1:])
    assert _resolve(service, *fuchu).office_code == "130000"


def test_without_a_representative_of_the_same_prefix_all_compete(service):
    stations = _stations({"99001": ("よそ", 34.07, 134.57)})
    assert _resolve(service, 34.07, 134.57, stations).class10_code == "360010"


def test_without_stations_there_is_no_answer(service):
    assert asyncio.run(service.resolve_area(34.0, 134.0, {})) is None
