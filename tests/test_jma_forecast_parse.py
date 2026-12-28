# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""The 府県天気予報 card's numbers, from part of JMA's Tokushima forecast."""
from datetime import date

from aiseed_weather.services.jma_forecast_service import JmaForecastService


def _area(code, **values):
    return {"area": {"code": code}, **values}


def _times(*stamps):
    return [f"2026-{stamp}:00:00+09:00" for stamp in stamps]


# Issued 2026-12-28 17:00 (office 360000), trimmed.
RAW = [
    {
        "publishingOffice": "徳島地方気象台",
        "reportDatetime": "2026-12-28T17:00:00+09:00",
        "timeSeries": [
            {"timeDefines": _times("12-28T17", "12-29T00"), "areas": [
                _area("360010", weatherCodes=["214", "210"],
                      weathers=["くもり　夜　雨", "くもり　昼過ぎ　から　時々　晴れ"]),
            ]},
            {"timeDefines": _times("12-28T18", "12-29T00", "12-29T06"), "areas": [
                _area("360010", pops=["50", "30", "20"]),
            ]},
            {"timeDefines": _times("12-29T00", "12-29T09"), "areas": [
                _area("71106", temps=["5", "11"]),
                _area("71266", temps=["4", "14"]),
            ]},
        ],
    },
    {
        "timeSeries": [
            {"timeDefines": _times("12-29T00", "12-30T00"), "areas": [
                _area("360000", weatherCodes=["210", "101"], pops=["", "10"],
                      reliabilities=["", ""]),
            ]},
            {"timeDefines": _times("12-29T00", "12-30T00"), "areas": [
                _area("71106", tempsMin=["", "4"], tempsMax=["", "11"]),
            ]},
        ],
    },
]


def _parse(tmp_path):
    service = JmaForecastService(data_dir=tmp_path)
    return service._parse_forecast(RAW, office_code="360000", class10_code="360010")


def test_tomorrow_is_filled_from_the_short_term_block(tmp_path):
    tomorrow, after = _parse(tmp_path).week_ahead
    assert tomorrow.date == date(2026, 12, 29)
    # The weekly station's (徳島) temperatures, not 日和佐's.
    assert (tomorrow.temp_min, tomorrow.temp_max) == (5.0, 11.0)
    assert tomorrow.precip_prob_pct == 30
    assert (after.temp_min, after.temp_max, after.precip_prob_pct) == (4.0, 11.0, 10)


def test_short_term_takes_the_days_highest_probability(tmp_path):
    today, tomorrow = _parse(tmp_path).short_term
    assert (today.precip_prob_pct, tomorrow.precip_prob_pct) == (50, 30)
    assert today.weather_code == 214


def test_temperatures_are_those_of_the_areas_own_station(tmp_path):
    """Tokyo's office lists 東京地方 and 小笠原諸島 with a station each."""
    def day(*values):
        return {"timeDefines": _times("12-30T00"), "areas": list(values)}

    raw = [
        {"reportDatetime": "2026-12-28T17:00:00+09:00", "timeSeries": []},
        {"timeSeries": [
            day(_area("130010", weatherCodes=["101"]),
                _area("130040", weatherCodes=["201"])),
            day(_area("44132", tempsMin=["3"], tempsMax=["11"]),
                _area("44301", tempsMin=["19"], tempsMax=["23"])),
        ]},
    ]
    service = JmaForecastService(data_dir=tmp_path)
    (only,) = service._parse_forecast(
        raw, office_code="130000", class10_code="130040",
    ).week_ahead
    assert (only.weather_code, only.temp_min, only.temp_max) == (201, 19.0, 23.0)
