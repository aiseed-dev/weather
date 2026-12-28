# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
from aiseed_weather.components.point_forecast_view import (
    _station_name,
    _timezone_note,
)
from aiseed_weather.models.point_location import Location
from aiseed_weather.services.jma_amedas_service import (
    AmedasStation,
    is_rain_only,
    nearest_temperature_stations,
)


def _station(sid: str, lat: float) -> AmedasStation:
    return AmedasStation(sid, "", f"地点{sid}", lat, 134.0, 0.0, "C")


STATIONS = {s.station_id: s for s in (
    _station("1", 34.00), _station("2", 34.01), _station("3", 34.10),
    _station("4", 34.20), _station("5", 34.30),
)}


def _ids(picked):
    return [station.station_id for station, _distance in picked]


def test_automatic_pick_takes_the_nearest_with_a_temperature():
    observations = {
        "1": {"prcp_1h": 0.0}, "2": {"prcp_1h": 0.0},
        "3": {"temp": 10.0}, "4": {"temp": 11.0}, "5": {"temp": 12.0},
    }
    assert _ids(nearest_temperature_stations(STATIONS, observations, 34.0, 134.0)) == [
        "3", "4", "5",
    ]


def test_automatic_pick_without_any_temperature_is_simply_the_nearest():
    assert _ids(nearest_temperature_stations(STATIONS, {}, 34.0, 134.0)) == [
        "1", "2", "3",
    ]


def test_rain_only_label():
    assert is_rain_only({"prcp_1h": 0.0})
    assert not is_rain_only({})
    for key in ("temp", "humidity", "wind_speed"):
        assert not is_rain_only({"prcp_1h": 0.0, key: 1.0})
    assert _station_name(STATIONS["1"], {"prcp_1h": 0.0}) == "地点1（雨量のみ）"
    assert _station_name(STATIONS["1"], {"temp": 1.0}) == "地点1"


def test_heading_names_the_timezone_only_outside_japan_time():
    tokyo = Location.new("徳島", 34.07, 134.56)
    london = Location.new("London", 51.5, -0.1, timezone_name="Europe/London")
    assert _timezone_note(tokyo) == ""
    assert _timezone_note(london) == "（現地時刻 Europe/London）"
