#!/usr/bin/env python3
"""/travel/ の日本以外の地点表 master/travel_places.json を作る（git で管理。libgweather のある PC で動かす）。

元:
    libgweather の Locations.xml と、日本語の訳 libgweather-4.0-locations.mo（GPL-2.0-or-later）
    master/world_cities.json（time-j.net の都市。GNOME に無い都市と、日本語名の補い）

名前は訳したり作ったりしない。訳が無ければ英語のまま。日本の都市は入れない
（日本の地点はアメダスで、生成のときに作る。weatherlib/travel.py）。

    ../.venv/bin/python build_travel_places.py [--version 4.4.4]
"""
from __future__ import annotations

import argparse
import gettext
import json
import math
import re
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parent
MASTER = BASE / "master"
XML = Path("/usr/share/libgweather-4/Locations.xml")
MO = Path("/usr/share/locale/ja/LC_MESSAGES/libgweather-4.0-locations.mo")
AIRPORT_KM = 50          # 都市の空港とみなす距離
AIRPORTS = 3             # 通報の無い局があるので、近い順に控えを持つ
SAME_KM = 30             # 30 km 以内で同じ名前なら同じ都市
TOUCH_KM = 5             # これだけ近ければ、綴りが違っても（Kiev と Kyiv）同じ都市
COLUMNS = ["id", "ja", "en", "country_ja", "country_en", "state_ja", "state_en",
           "lat", "lon", "tz", "airports", "source", "timej_place"]


def distance(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


def plain(name: str) -> str:
    """名前の突き合わせ用: 記号・空白・アクセントと、末尾の City を落とす。"""
    s = unicodedata.normalize("NFKD", name).casefold()
    s = re.sub(r"[^a-z0-9]", "", s)
    return s[:-4] if s.endswith("city") and len(s) > 4 else s


def japanese(text: str) -> bool:
    return bool(re.search(r"[ぁ-んァ-ヶ一-龥々]", text or ""))


def translator(mo: Path):
    with mo.open("rb") as f:
        catalog = gettext.GNUTranslations(f)

    def ja(node) -> str:
        """要素の名前の日本語（無ければ空）。msgctxt があれば、その文脈の訳だけを使う（同名の取り違えを防ぐ）。"""
        if node is None or not node.text:
            return ""
        context = node.get("msgctxt")
        got = catalog.pgettext(context, node.text) if context else catalog.gettext(node.text)
        return got if got != node.text and japanese(got) else ""
    return ja


def name_node(element):
    node = element.find("_name")
    return element.find("name") if node is None else node


def coordinates(element) -> tuple | None:
    text = element.findtext("coordinates")
    if not text:
        return None
    lat, lon = map(float, text.split())
    return lat, lon


def read_gnome(xml: Path, mo: Path) -> tuple[list[dict], dict[str, dict]]:
    """(都市の一覧, ICAO → 空港, 国コード → (国の日本語名, 英語名))。"""
    root = ET.parse(xml).getroot()
    ja = translator(mo)
    cities, airports, countries = [], {}, {}
    for country in root.iter("country"):
        code = country.findtext("iso-code") or ""
        zones = [z.get("id") for z in country.findall("timezones/timezone")]
        cname = name_node(country)
        countries[code] = (ja(cname), cname.text)

        def walk(parent, state, hint):
            for loc in parent.findall("location"):
                icao, at = loc.findtext("code"), coordinates(loc)
                if icao and at and re.fullmatch(r"[A-Z][A-Z0-9]{3}", icao):
                    airports[icao] = {"country": code, "at": at}
            for city in parent.findall("city"):
                node, at = name_node(city), coordinates(city)
                if node is None or at is None:
                    continue
                cities.append({
                    "cc": code, "en": node.text, "ja": ja(node), "country_en": cname.text,
                    "country_ja": ja(cname), "state_en": state[0], "state_ja": state[1], "at": at,
                    "tz": city.findtext("tz-hint") or hint or (zones[0] if len(zones) == 1 else None)})
            for sub in parent.findall("state"):
                s = name_node(sub)
                walk(sub, (s.text, ja(s)), sub.findtext("tz-hint") or hint)

        walk(country, ("", ""), country.findtext("tz-hint"))
    return cities, airports, countries


def near_airports(city: dict, airports: dict, first: str = "") -> list[list]:
    """[[ICAO, 都市からの km]] を近い順に。first（time-j.net が使う局）があれば先頭に。"""
    found = sorted((distance(city["at"], a["at"]), icao) for icao, a in airports.items()
                   if a["country"] == city["cc"])
    out = [[icao, round(d)] for d, icao in found if d <= AIRPORT_KM][:AIRPORTS]
    if first:
        known = airports.get(first)
        km = round(distance(city["at"], known["at"])) if known else None
        if km is not None and km > AIRPORT_KM:      # 元の座標どうしが合わないので、距離は言わない
            km = None
        out = [[first, km]] + [a for a in out if a[0] != first]
    return out[:AIRPORTS]


def match(world: dict, cities: list[dict]) -> dict | None:
    """time-j.net の都市と同じ GNOME の都市。"""
    at = (world["lat"], world["lng"])
    en = plain(world["place"].rsplit("/", 1)[-1].replace("_", " "))
    near = sorted((distance(at, c["at"]), i) for i, c in enumerate(cities)
                  if abs(c["at"][0] - at[0]) < 1)
    near = [(d, cities[i]) for d, i in near if d <= SAME_KM and "world" not in cities[i]]
    for _, c in near:
        if c["ja"] == world["name"] or plain(c["en"]) == en:
            return c
    return near[0][1] if near and near[0][0] <= TOUCH_KM else None


def build(cities: list[dict], airports: dict, world: list[dict], countries: dict | None = None,
          codes: dict | None = None) -> tuple[list[list], list[str]]:
    """codes は world_cities の place → 国コード（locations.json の alpha2）。"""
    cities = [c for c in cities if c["cc"] != "JP"]
    # world_cities は日本語の国名しか持たないので、国コード（無ければ国名）から英語の国名を引く
    by_country = {c["country_ja"]: (c["cc"], c["country_en"]) for c in cities if c["country_ja"]}
    added = []
    for w in world:
        if w["country"] == "日本":
            continue
        c = match(w, cities)
        if c is None:
            added.append(w)
            continue
        c["world"] = w["place"]
        c["icao_first"] = w["icao"]
        if not c["ja"] and japanese(w["name"]):
            c["ja"] = w["name"]
        c["country_ja"] = c["country_ja"] or w["country"]

    rows, seen, notes = [], {}, []
    for c in cities:
        if not c["tz"]:
            notes.append(f'時間帯が分からないので入れない: {c["cc"]} {c["en"]}')
            continue
        key = "/".join(x for x in ("g:" + c["cc"], c["state_en"], c["en"]) if x)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key += f"~{seen[key]}"
        rows.append([key, c["ja"], c["en"], c["country_ja"], c["country_en"], c["state_ja"], c["state_en"],
                     round(c["at"][0], 4), round(c["at"][1], 4), c["tz"],
                     near_airports(c, airports, c.get("icao_first", "")), "g", c.get("world", "")])
    for w in added:
        cc, country_en = by_country.get(w["country"], ("", ""))
        if (codes or {}).get(w["place"]):
            cc = codes[w["place"]]
            country_en = (countries or {}).get(cc, ("", country_en))[1]
        if not cc and w["icao"] in airports:
            cc = airports[w["icao"]]["country"]
        city = {"at": (w["lat"], w["lng"]), "cc": cc}
        en = w["place"].rsplit("/", 1)[-1].replace("_", " ")
        if not country_en:
            notes.append(f'英語の国名が分からない: {w["place"]}（{w["country"]}）')
        rows.append(["w:" + w["place"], w["name"], en, w["country"], country_en, "", "", round(w["lat"], 4),
                     round(w["lng"], 4), w["tz"], near_airports(city, airports, w["icao"]), "w", w["place"]])
    rows.sort(key=lambda r: (r[4], r[2], r[0]))
    return rows, notes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml", type=Path, default=XML)
    ap.add_argument("--mo", type=Path, default=MO)
    ap.add_argument("--locations", type=Path, default=Path.home() / "dev/worldtime-web/data/locations.json",
                    help="time-j.net の都市の国コード（読むだけ。無くても作れる）")
    ap.add_argument("--version", help="libgweather の版（省くと dpkg に聞く）")
    ap.add_argument("--out", type=Path, default=MASTER / "travel_places.json")
    args = ap.parse_args()
    version = args.version or subprocess.run(
        ["dpkg-query", "-W", "-f=${Version}", "libgweather-4-common"],
        capture_output=True, text=True, check=True).stdout.split("-")[0]
    cities, airports, countries = read_gnome(args.xml, args.mo)
    codes = {}
    if args.locations.is_file():
        codes = {x["id"]: x.get("alpha2", "") for x in json.loads(args.locations.read_text(encoding="utf-8"))}
    world = json.loads((MASTER / "world_cities.json").read_text(encoding="utf-8"))["cities"]
    rows, notes = build(cities, airports, world, countries, codes)
    meta = {"source": f"libgweather {version} (Locations.xml, ja), GPL-2.0-or-later; time-j.net world_cities.json",
            "version": version, "columns": COLUMNS}
    # 1 都市 1 行（git の差分が読めるように）
    body = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows)
    args.out.write_text('{"_meta":' + json.dumps(meta, ensure_ascii=False) + ',"places":[\n'
                        + body + "\n]}\n", encoding="utf-8")
    for n in notes:
        print(n)
    print(f'{args.out}: {len(rows)} 都市（GNOME {sum(r[11] == "g" for r in rows)}、'
          f'time-j.net から {sum(r[11] == "w" for r in rows)}、日本語名あり {sum(bool(r[1]) for r in rows)}、'
          f'空港あり {sum(bool(r[10]) for r in rows)}）、{args.out.stat().st_size:,} bytes')


if __name__ == "__main__":
    main()
