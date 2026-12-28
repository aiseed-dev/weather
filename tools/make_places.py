# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""Build the place list bundled with the app (地点を追加の「地名で探す」).

    python tools/make_places.py

Sources, both kept in git under WeatherStatic/:
  stations/amedastable.json  JMA's AMeDAS station table
  master/world_cities.json   the site's world city list
Output: src/aiseed_weather/data/places.json, one place per line:
  [name, kana, latitude, longitude, timezone, note]
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIONS = ROOT / "WeatherStatic" / "stations" / "amedastable.json"
CITIES = ROOT / "WeatherStatic" / "master" / "world_cities.json"
OUTPUT = ROOT / "src" / "aiseed_weather" / "data" / "places.json"

# The city list has no readings; a name written in katakana is its own.
_KATAKANA = re.compile(r"[ァ-ヶー・＝=（）\s]+")


def _degrees(pair: list[float]) -> float:
    degrees, minutes = pair
    return round(degrees + minutes / 60, 4)


def places(stations: dict, cities: list[dict]) -> list[list]:
    japan = [
        [s["kjName"], s["knName"], _degrees(s["lat"]), _degrees(s["lon"]),
         "Asia/Tokyo", "アメダス"]
        for _code, s in sorted(stations.items())
    ]
    world = [
        [c["name"], c["name"] if _KATAKANA.fullmatch(c["name"]) else "",
         round(c["lat"], 4), round(c["lng"], 4), c["tz"], c["country"]]
        for c in cities
    ]
    return japan + world


def main() -> None:
    rows = places(
        json.loads(STATIONS.read_text(encoding="utf-8")),
        json.loads(CITIES.read_text(encoding="utf-8"))["cities"],
    )
    meta = {
        "fields": ["name", "kana", "latitude", "longitude", "timezone", "note"],
        "sources": [
            "日本: 気象庁ホームページのアメダス地点一覧（amedastable.json）を加工",
            "海外: AIseed の世界の都市の一覧（world_cities.json）",
        ],
    }
    body = ",\n".join(
        json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        f'{{"_meta": {json.dumps(meta, ensure_ascii=False)},\n"places": [\n{body}\n]}}\n',
        encoding="utf-8", newline="\n",
    )
    print(f"{OUTPUT}: {len(rows)} places")


if __name__ == "__main__":
    main()
