# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""/travel/ の地点表（build_travel_places.py）と気候の統計（build_world_climate.py）。外へは出ない。"""

import csv
import json
import struct
import sys
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[2] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import build_travel_places as tp  # noqa: E402
import build_world_climate as wc  # noqa: E402

# ---------------------------------------------------------------- 地点表

XML = """<?xml version="1.0"?><gweather format="1.0"><region><_name>R</_name>
<country><_name>France</_name><iso-code>FR</iso-code><timezones><timezone id="Europe/Paris"/></timezones>
  <location><name>Paris CDG</name><code>LFPG</code><coordinates>49.0 2.55</coordinates></location>
  <city><_name msgctxt="City in France">Paris</_name><coordinates>48.866667 2.333333</coordinates></city>
</country>
<country><_name>United States</_name><iso-code>US</iso-code>
  <timezones><timezone id="America/Chicago"/><timezone id="America/New_York"/></timezones>
  <state><_name>Texas</_name><tz-hint>America/Chicago</tz-hint>
    <city><_name msgctxt="City in Texas, United States">Paris</_name><coordinates>33.66 -95.55</coordinates></city>
  </state>
  <city><_name>Nowhere</_name><coordinates>10 10</coordinates></city>
</country>
<country><_name>Japan</_name><iso-code>JP</iso-code><timezones><timezone id="Asia/Tokyo"/></timezones>
  <city><_name>Tokyo</_name><coordinates>35.68 139.76</coordinates></city>
</country>
</region></gweather>"""

# msgctxt ごとに訳が違う。文脈の無い「Paris」の訳は、文脈のある都市には使わない
TRANSLATIONS = {"City in France\x04Paris": "パリ", "Paris": "取り違え",
                "France": "フランス", "United States": "アメリカ", "Texas": "テキサス"}


def write_mo(path: Path, messages: dict) -> None:
    messages = {"": "Content-Type: text/plain; charset=UTF-8\n", **messages}
    keys = sorted(messages)
    ids = [k.encode() for k in keys]
    strs = [messages[k].encode() for k in keys]
    start = 7 * 4 + 16 * len(keys)
    offsets, blob = [], b""
    for group in (ids, strs):
        for item in group:
            offsets.append((len(item), start + len(blob)))
            blob += item + b"\0"
    table = b"".join(struct.pack("<II", *o) for o in offsets)
    head = struct.pack("<7I", 0x950412DE, 0, len(keys), 28, 28 + 8 * len(keys), 0, 0)
    path.write_bytes(head + table + blob)


def world(place, name, country, lat, lng, icao="", tz="Europe/Paris"):
    return {"place": place, "name": name, "country": country, "lat": lat, "lng": lng, "icao": icao, "tz": tz}


@pytest.fixture
def places(tmp_path):
    (tmp_path / "l.xml").write_text(XML, encoding="utf-8")
    write_mo(tmp_path / "l.mo", TRANSLATIONS)
    cities, airports, countries = tp.read_gnome(tmp_path / "l.xml", tmp_path / "l.mo")
    rows, notes = tp.build(cities, airports, [
        world("Europe/Paris", "パリ", "フランス", 48.85, 2.35, "LFPG"),
        world("Europe/Versailles_Test", "ベルサイユ", "フランス", 48.80, 2.13),
        world("Asia/Tokyo", "東京", "日本", 35.68, 139.75, "RJTT", "Asia/Tokyo"),
    ], countries, {})
    return {r[0]: dict(zip(tp.COLUMNS, r)) for r in rows}, notes


def test_translation_uses_the_context_and_japan_is_left_out(places):
    rows, notes = places
    assert rows["g:FR/Paris"]["ja"] == "パリ"
    assert rows["g:US/Texas/Paris"]["ja"] == ""            # 文脈の訳が無ければ英語のまま
    assert rows["g:US/Texas/Paris"]["tz"] == "America/Chicago"
    assert not [k for k in rows if k.startswith("g:JP") or "Tokyo" in k]
    assert any("Nowhere" in n for n in notes)              # 時間帯が分からない都市は入れない


def test_same_city_is_one_and_a_missing_city_is_added_with_its_mark(places):
    rows, _ = places
    assert rows["g:FR/Paris"]["timej_place"] == "Europe/Paris" and "w:Europe/Paris" not in rows
    added = rows["w:Europe/Versailles_Test"]
    assert (added["source"], added["country_en"], added["ja"]) == ("w", "France", "ベルサイユ")
    assert rows["g:FR/Paris"]["airports"][0][0] == "LFPG"


def test_an_airport_whose_coordinates_disagree_has_no_distance():
    airports = {"AAAA": {"country": "FR", "at": (10.0, 10.0)}}
    assert tp.near_airports({"at": (0.0, 0.0), "cc": "FR"}, airports, "AAAA") == [["AAAA", None]]
    assert tp.near_airports({"at": (0.0, 0.0), "cc": "FR"}, airports) == []


# ---------------------------------------------------------------- 平年値の CSV

HI, LO, PR = [20.0] * 12, [10.0] * 12, [50.0] * 12


def write_csvs(folder: Path, stations: list[dict]) -> None:
    for elem, key in wc.ELEMENTS.items():
        lines = ["Elem,Rgn,ID,WIGOS_ID,Latitude,Longitude,Elevation,Country,Station,"
                 + ",".join("JFMAMJJASOND") + ",Annual"]
        for i, s in enumerate(stations):
            values = s.get(key, {"tmax": HI, "tmin": LO, "prcp": PR}.get(key))
            if values is None:
                continue
            # 国名のコンマは引用符で囲まれていない（配布物のまま。Hong_Kong,_China）
            row = ["1", "1", s.get("id", f"{i:08d}"), "w", str(s.get("lat", i)), str(s.get("lon", i)), "5.0",
                   s.get("country", "Aland"), s.get("name", f"S{i}"),
                   *(str(-99.9 if v is None else v) for v in values), "0"]
            lines.append(",".join(row))
        (folder / f"wmo_normals_9120_{elem}.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def read(tmp_path, stations):
    write_csvs(tmp_path, stations)
    got, excluded = wc.read_stations(tmp_path)
    return {s["name"]: s for s in got.values()}, excluded


def test_a_comma_in_the_country_does_not_shift_the_columns(tmp_path):
    got, _ = read(tmp_path, [{"name": "HKO", "country": "Hong_Kong,_China"}])
    assert got["HKO"]["tmax"] == HI and got["HKO"]["country"] == "Hong_Kong,_China"


def test_a_station_without_all_three_elements_is_not_used(tmp_path):
    got, _ = read(tmp_path, [
        {"name": "norain", "prcp": None},
        {"name": "hole", "tmin": LO[:5] + [None] + LO[6:]},
        {"name": "ok", "days": [None] * 12},
    ])
    assert list(got) == ["ok"] and got["ok"]["days"] == [None] * 12


def test_obviously_wrong_values_are_removed_and_listed(tmp_path):
    got, excluded = read(tmp_path, [
        {"name": "upside", "tmax": [5.0] * 12},
        {"name": "hot", "tmin": [205.0] * 12},
        {"name": "avg", "tavg": [30.0] * 12},
        {"name": "days", "days": [40.0] * 12},
        {"name": "twin-a", "lat": 40, "lon": 40},
        {"name": "twin-b", "lat": 40, "lon": 40, "tmax": [21.0] * 12},
    ])
    assert sorted(got) == ["avg", "days"]
    assert "tavg" not in got["avg"] and "days" not in got["days"]
    assert {e[0] for e in excluded} == {"upside", "hot", "avg", "days", "twin-a", "twin-b"}


def test_extremes_are_removed_only_where_there_is_evidence(tmp_path):
    wide = {"tmax": [24.6] * 12, "tmin": [3.4] * 12, "tavg": [14.0] * 12}   # 実際のビショップと同じ 10.6 度
    got, _ = read(tmp_path, [
        {"name": "bishop", "country": "United_States", **wide},            # 乾いた土地: 残す
        {"name": "durango", "country": "Mexico", **wide, "tmax": [27.6] * 12},   # 13.6 度: 月の極値
        {"name": "erbent", "country": "Turkmenistan", **wide},
        {"name": "bereket", "country": "Turkmenistan", "tavg": [15.0] * 12},
    ])
    assert sorted(got) == ["bereket", "bishop"]


# ---------------------------------------------------------------- 都市と結ぶ


def station(lat, lon, **kw):
    return {"name": "N", "country": "C", "lat": lat, "lon": lon, "elev": 5.0, "tmax": HI, "tmin": LO,
            "prcp": PR, **kw}


def place(pid, lat, lon, timej=""):
    return [pid, "", "City", "", "C", "", "", lat, lon, "UTC", [], "g", timej]


def entry(**series):
    names = {"tmax": "平均最高気温 °C", "tmin": "平均最低気温 °C", "prcp": "平均降水量 (mm)", "days": "平均降水日数"}
    data = {"tmax": HI, "tmin": LO, "prcp": PR, **series}
    return {"city_name": "Old", "institute": "I", "url": "http://example.test/",
            "series": [{"name": names[k], "data": v} for k, v in data.items() if v is not None]}


def test_nearest_station_within_30_km_else_the_old_statistics_else_nothing():
    stations = {("1", "near", 0, 0): station(0.1, 0), ("2", "far", 0, 0): station(0.2, 0),
                ("3", "x", 0, 0): station(10.3, 0)}          # 都市 b から 33 km
    links, used, old, review = wc.link(
        [place("a", 0, 0, "t/a"), place("b", 10, 0, "t/b"), place("c", 20, 0)],
        stations, {"w/a": entry(), "w/b": entry()}, {"t/a": "w/a", "t/b": "w/b"})
    assert links["a"]["s"] == "C/1/near" and links["a"]["km"] == 11.1
    assert links["b"] == {"agency": ["I", "http://example.test/"], "w": "w/b"}
    assert "c" not in links                                   # 近い都市で代えない
    assert list(used) == ["C/1/near"] and old["w/b"]["institute"] == "I"
    assert [r[-1] for r in review] == ["都市の標高が不明", "期間不明"]


@pytest.mark.parametrize("series", [{"prcp": None}, {"tmax": HI[:11] + [None]}, {"tmax": [0.0] * 12}])
def test_old_statistics_need_the_three_elements(series):
    assert wc.wwis_block(entry(**series)) is None
    assert wc.wwis_block(entry(days=None))["tmax"] == HI


# ---------------------------------------------------------------- git に入れた表

MASTER = SITE / "master"


def test_committed_tables_agree():
    places = json.loads((MASTER / "travel_places.json").read_text(encoding="utf-8"))
    rows = {r[0]: dict(zip(places["_meta"]["columns"], r)) for r in places["places"]}
    assert len(rows) == len(places["places"]) and "GPL-2.0" in places["_meta"]["source"]
    assert not [r for r in rows.values() if r["country_en"] == "Japan"]
    climate = json.loads((MASTER / "world_climate.json").read_text(encoding="utf-8"))
    for pid, link in climate["places"].items():
        assert pid in rows
        if "s" in link:
            assert link["km"] <= wc.KM
            block = climate["stations"][link["s"]]
            assert block["name"]
        elif "w" in link:
            block = climate["wwis"][link["w"]]
        else:
            continue
        assert all(len(block[e]) == 12 and None not in block[e] for e in wc.REQUIRED)

    def kinds(name):
        return {k for pid, r in rows.items() if r["en"] == name and r["source"] == "g"
                for k in climate["places"].get(pid, {}) if k in ("s", "w")}

    assert kinds("Hanoi") == {"w"}
    assert kinds("Taipei") == set()      # 手元の climate.json に台北の統計が無い（id はあるが中身が無い）
    assert "s" in kinds("Guam") | kinds("Hagåtña")
    cebu = [pid for pid, r in rows.items() if r["ja"] == "セブ島"]
    assert "s" in climate["places"][cebu[0]]
    with (MASTER / "world_climate_links.tsv").open(encoding="utf-8") as f:
        listed = {r["place"] for r in csv.DictReader(f, delimiter="\t")}
    assert listed == {p for p, v in climate["places"].items() if "s" in v or "w" in v}


def test_published_climate_has_no_extremes_and_no_bare_agency():
    """同梱する表に、極値の入った地点と、統計の無い機関名だけの都市が無い。"""
    import json
    from pathlib import Path
    doc = json.loads((Path(__file__).parents[2] / "WeatherStatic/master/world_climate.json").read_text(encoding="utf-8"))
    assert all("s" in v or "w" in v for v in doc["places"].values())
    for s in doc["stations"].values():
        if s.get("tavg") and None not in s["tavg"]:
            assert sum(h - m for h, m in zip(s["tmax"], s["tavg"])) / 12 <= 12, s["name"]
