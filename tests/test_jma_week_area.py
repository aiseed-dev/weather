# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""区域がまとめられる時期の予報。別の区域の予報を出さない。気象庁には取りに行かない。"""
import asyncio
import json

import httpx
import pytest

from aiseed_weather.services.jma_forecast_service import JmaForecastService

# jma.go.jp/bosai/forecast/const/week_area05.json の一部（2027-01-01）
WEEK_AREA05 = {
    "014030": ["014000", "014030"],
    "020010": ["020000", "020010", "020100"],
    "020020": ["020000", "020200", "020100"],
    "020030": ["020000", "020200", "020030"],
}


def _area(code, **values):
    return {"area": {"code": code}, **values}


def _times(*stamps):
    return [f"2027-{stamp}:00:00+09:00" for stamp in stamps]


def _raw(week, stations, short=("020010", "020020", "020030")):
    """``week``: [(区域, 天気コード)]、``stations``: [(地点, 最高気温)]。"""
    return [
        {
            "publishingOffice": "青森地方気象台",
            "reportDatetime": "2027-01-01T11:00:00+09:00",
            "timeSeries": [
                {"timeDefines": _times("01-01T11"), "areas": [
                    _area(c, weatherCodes=[str(100 + i)], weathers=[c])
                    for i, c in enumerate(short)]},
            ],
        },
        {"timeSeries": [
            {"timeDefines": _times("01-03T00"), "areas": [
                _area(c, weatherCodes=[code], pops=["10"], reliabilities=["A"])
                for c, code in week]},
            {"timeDefines": _times("01-03T00"), "areas": [
                _area(s, tempsMin=["0"], tempsMax=[t]) for s, t in stations]},
        ]},
    ]


TODAY = _raw([("020100", "200"), ("020030", "101")], [("31312", "3"), ("31602", "5")])
MERGED = _raw([("020010", "200"), ("020200", "101")], [("31312", "3"), ("31602", "5")])


def _service(tmp_path, raw, monkeypatch, *, table=WEEK_AREA05, office="020000"):
    def offline(*args, **kwargs):
        raise httpx.ConnectError("no network in tests")

    monkeypatch.setattr(httpx.AsyncClient, "send", offline)
    service = JmaForecastService(data_dir=tmp_path)
    cache = tmp_path / "jma" / "forecast"
    (cache / f"forecast_{office}.json").write_text(json.dumps(raw), encoding="utf-8")
    if table is not None:
        (cache / "week_area05.json").write_text(json.dumps(table), encoding="utf-8")
    return service


def _week(service, class10, office="020000"):
    bundle = asyncio.run(service.fetch(office, class10))
    return [(d.weather_code, d.temp_max) for d in bundle.week_ahead]


@pytest.mark.parametrize("raw, class10, want", [
    (TODAY, "020010", (200, 3.0)),    # 津軽 ← 津軽・下北
    (TODAY, "020020", (200, 3.0)),    # 下北 ← 津軽・下北
    (TODAY, "020030", (101, 5.0)),    # 三八上北
    (MERGED, "020010", (200, 3.0)),
    (MERGED, "020020", (101, 5.0)),   # 下北 ← 下北・三八上北（津軽ではない）
    (MERGED, "020030", (101, 5.0)),
])
def test_week_is_that_of_the_area_holding_the_class10(tmp_path, monkeypatch, raw, class10, want):
    assert _week(_service(tmp_path, raw, monkeypatch), class10) == [want]


def test_without_the_table_only_an_exact_or_single_area_is_shown(tmp_path, monkeypatch):
    service = _service(tmp_path, MERGED, monkeypatch, table=None)
    assert _week(service, "020010") == [(200, 3.0)]
    assert _week(service, "020020") == []


def test_a_single_area_is_used(tmp_path, monkeypatch):
    raw = _raw([("020000", "101")], [("31312", "3")])
    service = _service(tmp_path, raw, monkeypatch, table=None)
    assert _week(service, "020020") == [(101, 3.0)]


def test_short_term_never_borrows_another_area(tmp_path, monkeypatch):
    raw = _raw([("020100", "200")], [("31312", "3")], short=("020010", "020030"))
    service = _service(tmp_path, raw, monkeypatch)
    bundle = asyncio.run(service.fetch("020000", "020020"))
    assert bundle.short_term == []


@pytest.mark.parametrize("office, file", [
    ("014030", "014100"),     # 十勝
    ("460040", "460100"),     # 奄美
    ("020000", "020000"),
])
def test_offices_without_a_file_use_the_one_that_holds_them(tmp_path, monkeypatch, office, file):
    asked = []

    async def answer(client, request, **kwargs):
        asked.append(str(request.url))
        body = WEEK_AREA05 if "week_area05" in str(request.url) else TODAY
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", answer)
    asyncio.run(JmaForecastService(data_dir=tmp_path).fetch(office, "020010"))

    forecasts = [u for u in asked if "/data/forecast/" in u]
    assert forecasts == [f"https://www.jma.go.jp/bosai/forecast/data/forecast/{file}.json"]


def test_the_card_is_built_with_nothing_to_show():
    from datetime import datetime

    from aiseed_weather.components.point_forecast_view import _jma_forecast_card
    from aiseed_weather.services.jma_forecast_service import ForecastBundle

    card = _jma_forecast_card(ForecastBundle(
        office_code="020000", office_name="", class10_code="020020", class10_name="",
        publishing_office="青森地方気象台", report_datetime=datetime(2027, 1, 1, 11),
        short_term=[], week_ahead=[],
    ))
    texts = [getattr(c, "value", None) for c in card.content.controls]
    assert "今日・明日の予報なし" in texts
    assert "週間予報なし" in texts
