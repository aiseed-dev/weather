# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""JMA 府県天気予報 fetcher.

The forecast endpoint (``/bosai/forecast/data/forecast/{office}.json``)
returns a list with two ``timeSeries`` publishers:

 1. **Short term** (today / tomorrow / day-after-tomorrow). Each
    sub-element holds weather codes, winds, and waves at a 6-hour
    cadence, plus per-day max-temperature arrays.
 2. **Week-ahead** (today..+7d). Per-day weather codes, max temp,
    min temp, and reliability flags ('A' / 'B' / 'C').

The JMA hierarchy is::

    centers (regional headquarters)
      └── offices (e.g. '130000' Tokyo) ← forecast keyed here
            └── class10 (e.g. '130010' 東京地方) ← timeSeries area key
                  └── class15
                        └── class20 (AMeDAS-level point granularity)

A (lat, lon) is resolved with JMA's ``forecast_area.json``, which names the
representative AMeDAS stations of each class10 area:
``{office: [{"class10", "amedas": [station id, …], "class20"}, …]}``.
See ``resolve_area``.

Inside a forecast file an area may cover several class10 areas, and JMA
changes the grouping with the season (青森 is 津軽・下北 on some days and
下北・三八上北 on others). ``week_area05.json`` lists, per class10, the area
codes to look for. Another area's forecast is never shown in its place.

Cache window is 1 hour: JMA's official update cadence is 05:00 /
11:00 / 17:00 JST so a short cache window is enough to dedupe a
session's repeated reads without serving anything materially stale.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from aiseed_weather.services import jma_endpoints
from aiseed_weather.services.jma_amedas_service import (
    AmedasStation, haversine_km,
)

logger = logging.getLogger(__name__)


CACHE_WINDOW_SECONDS = 60 * 60
AREA_TABLE_CACHE_DAYS = 30
# Offices without a forecast file of their own (404), and the file that holds them.
FORECAST_FILE_OF = {"014030": "014100", "460040": "460100"}


@dataclass(frozen=True)
class AreaResolution:
    """Result of mapping (lat, lon) → JMA forecast area.

    ``office_code`` keys the forecast endpoint;
    ``class10_code`` keys the per-area arrays inside the response.
    """
    office_code: str
    office_name: str
    class10_code: str
    class10_name: str
    distance_km: float


@dataclass(frozen=True)
class DailyForecast:
    """One day's headline forecast — short-term days carry weather
    code + min/max temp; week-ahead days additionally carry a
    precipitation probability and a reliability flag."""
    date: date
    weather_code: int | None
    weather_text: str | None
    temp_max: float | None
    temp_min: float | None
    precip_prob_pct: int | None
    reliability: str | None  # 'A' / 'B' / 'C' or None


@dataclass(frozen=True)
class ForecastBundle:
    office_code: str
    office_name: str
    class10_code: str
    class10_name: str
    publishing_office: str
    report_datetime: datetime
    short_term: list[DailyForecast]
    week_ahead: list[DailyForecast]


class JmaForecastService:
    """Forecast fetcher with disk-cached area table + per-office
    forecast JSON. Cache windows: 30 days for the area hierarchy
    (which never changes between releases), 1 hour for forecasts
    (JMA publishes 3× per day).
    """

    def __init__(self, *, data_dir: Path):
        self._cache_dir = data_dir / "jma" / "forecast"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._area_table_path = self._cache_dir / "area.json"
        self._forecast_area_path = self._cache_dir / "forecast_area.json"
        self._week_area_path = self._cache_dir / "week_area05.json"
        self._fetch_lock = asyncio.Lock()

    # ── public API ───────────────────────────────────────────────

    async def area_table(self) -> dict[str, Any]:
        """Names and hierarchy of the areas (``area.json``)."""
        return await self._table(self._area_table_path, jma_endpoints.AREA_TABLE)

    async def forecast_area(self) -> dict[str, Any]:
        """Representative AMeDAS stations of each class10 area, by office."""
        return await self._table(
            self._forecast_area_path, jma_endpoints.FORECAST_AREA,
        )

    async def week_areas(self, class10_code: str) -> tuple[str, ...]:
        """Area codes that may hold ``class10_code``, in JMA's order.

        Empty when the table cannot be had: then only an exact or a single
        area is shown.
        """
        try:
            table = await self._table(self._week_area_path, jma_endpoints.WEEK_AREA05)
            return tuple(str(c) for c in table.get(class10_code) or ())
        except (httpx.HTTPError, OSError, ValueError):
            logger.warning("week_area05.json unavailable", exc_info=True)
            return ()

    async def resolve_area(
        self,
        latitude: float,
        longitude: float,
        amedas_stations: dict[str, AmedasStation] | None = None,
    ) -> AreaResolution | None:
        """The forecast area for (lat, lon).

        Take the AMeDAS station nearest to the point; among the
        representative stations whose id starts with the same two digits,
        the nearest one gives the class10 area and its office. Those digits
        are the prefecture (the region in Hokkaido), so a representative
        just across a border does not win. With none of that prefix, all
        representatives compete. Representatives missing from the station
        table are skipped. ``distance_km`` is to the chosen representative.
        A point near a border can still fall on the wrong side; the
        location settings let the user override the office.
        """
        if not amedas_stations:
            return None

        def distance(station: AmedasStation) -> float:
            return haversine_km(
                latitude, longitude, station.latitude, station.longitude,
            )

        forecast_area = await self.forecast_area()
        representatives = [
            (str(office), str(entry["class10"]), amedas_stations[str(station_id)])
            for office, entries in forecast_area.items()
            for entry in entries
            for station_id in entry.get("amedas") or []
            if str(station_id) in amedas_stations
        ]
        if not representatives:
            return None
        nearest = min(amedas_stations.values(), key=distance)
        prefix = nearest.station_id[:2]
        office_code, class10_code, station = min(
            [r for r in representatives if r[2].station_id.startswith(prefix)]
            or representatives,
            key=lambda r: distance(r[2]),
        )

        area_table = await self.area_table()
        offices = area_table.get("offices") or {}
        class10s = area_table.get("class10s") or {}
        return AreaResolution(
            office_code=office_code,
            office_name=str(offices.get(office_code, {}).get("name") or ""),
            class10_code=class10_code,
            class10_name=str(class10s.get(class10_code, {}).get("name") or ""),
            distance_km=distance(station),
        )

    async def fetch(
        self, office_code: str, class10_code: str, *,
        force: bool = False,
    ) -> ForecastBundle:
        file_code = FORECAST_FILE_OF.get(office_code, office_code)
        cache_path = self._cache_dir / f"forecast_{file_code}.json"
        candidates = await self.week_areas(class10_code)
        if not force and self._forecast_cache_is_fresh(cache_path):
            try:
                return self._parse_forecast(
                    json.loads(cache_path.read_text("utf-8")),
                    office_code=office_code, class10_code=class10_code,
                    candidates=candidates,
                )
            except (OSError, json.JSONDecodeError, KeyError):
                logger.exception(
                    "Cached forecast unreadable; re-downloading",
                )
        async with self._fetch_lock:
            if not force and self._forecast_cache_is_fresh(cache_path):
                return self._parse_forecast(
                    json.loads(cache_path.read_text("utf-8")),
                    office_code=office_code, class10_code=class10_code,
                    candidates=candidates,
                )
            return await self._download_forecast(
                office_code=office_code, class10_code=class10_code,
                cache_path=cache_path, candidates=candidates,
            )

    # ── cache helpers ────────────────────────────────────────────

    def _table_is_fresh(self, path: Path) -> bool:
        if not path.exists():
            return False
        age_days = (time.time() - path.stat().st_mtime) / 86400
        return age_days < AREA_TABLE_CACHE_DAYS

    def _forecast_cache_is_fresh(self, path: Path) -> bool:
        if not path.exists():
            return False
        age = time.time() - path.stat().st_mtime
        return age < CACHE_WINDOW_SECONDS

    # ── network ──────────────────────────────────────────────────

    async def _table(self, path: Path, url: str) -> dict[str, Any]:
        """A JMA constant table: the disk copy for 30 days, else a download."""
        if self._table_is_fresh(path):
            try:
                return json.loads(path.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                logger.exception("%s unreadable; re-downloading", path.name)
        headers = {"User-Agent": jma_endpoints.USER_AGENT}
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            raw = resp.json()
        try:
            path.write_text(json.dumps(raw, ensure_ascii=False), "utf-8")
        except OSError:
            logger.exception("Could not persist %s", path.name)
        return raw

    async def _download_forecast(
        self, *, office_code: str, class10_code: str, cache_path: Path,
        candidates: tuple[str, ...],
    ) -> ForecastBundle:
        url = jma_endpoints.FORECAST_OFFICE.format(
            office_code=FORECAST_FILE_OF.get(office_code, office_code),
        )
        headers = {"User-Agent": jma_endpoints.USER_AGENT}
        logger.info("Fetching JMA forecast for office %s", office_code)
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            raw = resp.json()
        try:
            cache_path.write_text(
                json.dumps(raw, ensure_ascii=False), "utf-8",
            )
        except OSError:
            logger.exception("Could not persist forecast cache: %s", cache_path)
        return self._parse_forecast(
            raw, office_code=office_code, class10_code=class10_code,
            candidates=candidates,
        )

    # ── parsing ──────────────────────────────────────────────────

    def _parse_forecast(
        self, raw: list[dict[str, Any]],
        *, office_code: str, class10_code: str,
        candidates: tuple[str, ...] = (),
    ) -> ForecastBundle:
        """Pick the entries for our class10 area out of the two
        publishers in the JMA response. The schema is verbose but
        positional: each ``timeSeries`` row pairs a list of
        ``timeDefines`` (timestamps) with parallel ``areas[].<var>``
        arrays, all in the same JST order.
        """
        if not raw or not isinstance(raw, list) or len(raw) == 0:
            raise ValueError("Empty JMA forecast response")
        head = raw[0]
        publish_office = str(head.get("publishingOffice") or "")
        report_dt = datetime.fromisoformat(head["reportDatetime"])

        short_term = self._extract_short_term(
            head.get("timeSeries") or [], (class10_code, *candidates),
        )
        week_ahead: list[DailyForecast] = []
        if len(raw) > 1:
            week_series = raw[1].get("timeSeries") or []
            week_codes = (*candidates, class10_code)
            week_ahead = self._extract_week_ahead(week_series, week_codes)
            week_ahead = _fill_tomorrow(
                week_ahead, short_term, report_dt.date() + timedelta(days=1),
                head.get("timeSeries") or [],
                _week_station(week_series, week_codes),
            )

        return ForecastBundle(
            office_code=office_code,
            office_name="",  # filled by the resolver / caller
            class10_code=class10_code,
            class10_name="",
            publishing_office=publish_office,
            report_datetime=report_dt,
            short_term=short_term,
            week_ahead=week_ahead,
        )

    def _extract_short_term(
        self, time_series: list[dict[str, Any]], codes: tuple[str, ...],
    ) -> list[DailyForecast]:
        # The first publisher block typically has three rows:
        #  row 0: weather codes (6-hourly cadence, indexed by class10)
        #  row 1: pops (precip-prob % for 0-6/6-12/12-18/18-24)
        #  row 2: per-day temps for AMeDAS-class20 points
        weather_by_day: dict[date, tuple[int | None, str | None]] = {}
        pop_by_day: dict[date, int] = {}

        if time_series:
            row = time_series[0]
            times = [
                datetime.fromisoformat(t)
                for t in row.get("timeDefines", [])
            ]
            area = _find_area(row.get("areas") or [], codes)
            if area is not None:
                day_codes = area.get("weatherCodes") or []
                texts = area.get("weathers") or []
                for i, ts in enumerate(times):
                    day = ts.date()
                    if day in weather_by_day:
                        continue
                    code = _safe_int(day_codes[i]) if i < len(day_codes) else None
                    text = (
                        str(texts[i]) if i < len(texts) and texts[i] else None
                    )
                    weather_by_day[day] = (code, text)

        if len(time_series) > 1:
            row = time_series[1]
            times = [
                datetime.fromisoformat(t)
                for t in row.get("timeDefines", [])
            ]
            area = _find_area(row.get("areas") or [], codes)
            if area is not None:
                pops = area.get("pops") or []
                for i, ts in enumerate(times):
                    day = ts.date()
                    p = _safe_int(pops[i]) if i < len(pops) else None
                    if p is None:
                        continue
                    # JMA emits per-6h pops; expose the day's max
                    # as the headline figure.
                    pop_by_day[day] = max(pop_by_day.get(day, 0), p)

        # Day temps in short-term are 'today's max / tomorrow's min'
        # bundled inconsistently; we let the week-ahead block carry
        # the canonical min/max numbers instead, leaving short-term
        # to just weather+pop.
        out: list[DailyForecast] = []
        for day in sorted(weather_by_day.keys()):
            code, text = weather_by_day[day]
            out.append(DailyForecast(
                date=day,
                weather_code=code,
                weather_text=text,
                temp_max=None,
                temp_min=None,
                precip_prob_pct=pop_by_day.get(day),
                reliability=None,
            ))
        return out

    def _extract_week_ahead(
        self, time_series: list[dict[str, Any]], codes_to_find: tuple[str, ...],
    ) -> list[DailyForecast]:
        # The second publisher block has two rows:
        #  row 0: per-day weather codes + pops + reliability for the
        #         class10 area
        #  row 1: per-day min/max temps for a representative AMeDAS
        #         station (codes vary by office)
        codes_by_day: dict[date, int | None] = {}
        pops_by_day: dict[date, int | None] = {}
        rel_by_day: dict[date, str | None] = {}
        if time_series:
            row = time_series[0]
            times = [
                datetime.fromisoformat(t)
                for t in row.get("timeDefines", [])
            ]
            area = _find_area(row.get("areas") or [], codes_to_find)
            if area is not None:
                codes = area.get("weatherCodes") or []
                pops = area.get("pops") or []
                rels = area.get("reliabilities") or []
                for i, ts in enumerate(times):
                    day = ts.date()
                    codes_by_day[day] = (
                        _safe_int(codes[i]) if i < len(codes) else None
                    )
                    pops_by_day[day] = (
                        _safe_int(pops[i]) if i < len(pops) else None
                    )
                    rel_by_day[day] = (
                        str(rels[i]) if i < len(rels) and rels[i] else None
                    )

        tmin_by_day: dict[date, float | None] = {}
        tmax_by_day: dict[date, float | None] = {}
        if len(time_series) > 1:
            row = time_series[1]
            times = [
                datetime.fromisoformat(t)
                for t in row.get("timeDefines", [])
            ]
            area = _week_station(time_series, codes_to_find)
            if area is not None:
                tmins = area.get("tempsMin") or []
                tmaxs = area.get("tempsMax") or []
                for i, ts in enumerate(times):
                    day = ts.date()
                    tmin_by_day[day] = (
                        _safe_float(tmins[i]) if i < len(tmins) else None
                    )
                    tmax_by_day[day] = (
                        _safe_float(tmaxs[i]) if i < len(tmaxs) else None
                    )

        days = sorted(set(codes_by_day) | set(tmin_by_day) | set(tmax_by_day))
        out: list[DailyForecast] = []
        for day in days:
            out.append(DailyForecast(
                date=day,
                weather_code=codes_by_day.get(day),
                weather_text=None,
                temp_max=tmax_by_day.get(day),
                temp_min=tmin_by_day.get(day),
                precip_prob_pct=pops_by_day.get(day),
                reliability=rel_by_day.get(day),
            ))
        return out


def _week_station(
    week_series: list[dict[str, Any]], codes: tuple[str, ...],
) -> dict[str, Any] | None:
    """The weekly temperature station of the chosen weekly area.

    Its code is a station id, not an area code. The two rows list areas and
    stations in the same order; with a single area or station there is one
    to take. Otherwise none, rather than another area's.
    """
    if len(week_series) < 2:
        return None
    areas = week_series[0].get("areas") or []
    stations = week_series[1].get("areas") or []
    index = _area_index(areas, codes)
    if index is None or not stations:
        return None
    if len(stations) == len(areas):
        return stations[index]
    if len(areas) == 1 or len(stations) == 1:
        return stations[0]
    return None


def _fill_tomorrow(
    week_ahead: list[DailyForecast],
    short_term: list[DailyForecast],
    tomorrow: date,
    short_series: list[dict[str, Any]],
    week_station: dict[str, Any] | None,
) -> list[DailyForecast]:
    """JMA leaves tomorrow's temperatures and rain probability empty in the
    weekly block because the short-term block has them (its own page takes
    them from there). Temperatures come from the same station as the rest of
    the week: at 00:00 the minimum, at 09:00 the maximum."""
    pop = next(
        (d.precip_prob_pct for d in short_term if d.date == tomorrow), None,
    )
    tmin = tmax = None
    station = (week_station or {}).get("area", {}).get("code")
    for row in short_series:
        for area in row.get("areas") or []:
            if "temps" not in area or area.get("area", {}).get("code") != station:
                continue
            for stamp, value in zip(row.get("timeDefines", []), area["temps"]):
                when = datetime.fromisoformat(stamp)
                if when.date() != tomorrow:
                    continue
                if when.hour == 0:
                    tmin = _safe_float(value)
                elif when.hour == 9:
                    tmax = _safe_float(value)

    def filled(day: DailyForecast) -> DailyForecast:
        if day.date != tomorrow:
            return day
        return replace(
            day,
            temp_min=tmin if day.temp_min is None else day.temp_min,
            temp_max=tmax if day.temp_max is None else day.temp_max,
            precip_prob_pct=(
                pop if day.precip_prob_pct is None else day.precip_prob_pct
            ),
        )

    return [filled(day) for day in week_ahead]


def _area_index(
    areas: list[dict[str, Any]], codes: tuple[str, ...],
) -> int | None:
    """Index of the first of ``codes`` present; a lone area is taken as it is."""
    present = [str((a.get("area") or {}).get("code")) for a in areas]
    for code in codes:
        if code in present:
            return present.index(code)
    return 0 if len(areas) == 1 else None


def _find_area(
    areas: list[dict[str, Any]], codes: tuple[str, ...],
) -> dict[str, Any] | None:
    index = _area_index(areas, codes)
    return None if index is None else areas[index]


def _safe_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
