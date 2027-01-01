#!/usr/bin/env python3
"""/travel/ の海外の月ごとの気候 master/world_climate.json を作る（git で管理）。

    ../.venv/bin/python build_world_climate.py CSVのフォルダ climate.json locations.json

1. WMO 平年値 1991〜2020（NOAA NCEI Accession 0253808 の要素ごとの CSV）: 都市から 30 km 以内で
   いちばん近い、最高・最低・降水量の 12 か月がそろう地点。
2. 無い都市だけ、WMO World Weather Information Service の統計（worldtime-web の data/climate.json。
   locations.json の id → wmo で結ぶ。期間は分からない）。
値は変えない。おかしい物は直さずに除き、_meta.excluded と一覧に残す。
自動で結んだ一覧は master/world_climate_links.tsv（人が見る）。
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
from pathlib import Path

BASE = Path(__file__).resolve().parent
MASTER = BASE / "master"
KM = 30
# 設計では「都市と標高が 300 m 以上違えば結ばない」。地点表の元に都市の標高が無いので、この判定はできない。
# 代わりに、結んだ全部に「標高が不明」の印を付け、地点がこれより高い物は人が先に見る
REVIEW_HEIGHT_M = 500
MISSING = -99.9
# 最高・最低の欄に「月平均の最高・最低」でなく、その月の極値に近い値が入っている国。
# 根拠は、同じ都市の WWIS の統計との差（2027-01-01 に比べた。平年値 − WWIS、12 か月の平均）。
# WWIS のある 111 か国・232 都市のうち、最高が 3 度以上高く最低が 3 度以上低いのはこの国だけ
#（トルクメニスタンは比べられる地点が無く、下の TAVG との差と、首都の WWIS との開きから）。
EXTREME_COUNTRIES = {
    "Mongolia": "ウランバートルで最高 +10.5・最低 −7.0 度、ホブドで +10.4・−6.8 度",
    "Armenia": "エレバンで最高 +6.6・最低 −3.3 度",
    "Oman": "マスカットで最高 +7.2・最低 −3.6 度（Muscat_Int は 7 月の最高 46.9 度、WWIS は 38.0 度）",
    "Niger": "ニアメで最高 +4.0・最低 −3.3 度",
    "Turkmenistan": "1 月の最高が 20 度前後の地点が並ぶ（首都アシガバートの WWIS は 1 月 7.4 度）",
}
# 上の国でも、最高と平均気温の差がふつうの地点は使う。ほかの国の中央値は 8 度より小さく、
# この 5 か国の中央値は 11〜16 度
EXTREME_ABOVE_MEAN = 8.0
# どの国でも、これより離れていれば除く。都市に結んだ 1,548 地点では、乾いた高地（アメリカのビショップ）の 10.6 度が
# いちばん大きく、その上はメキシコの 2 地点（ドゥランゴ、サルティーヨ。どちらも 13.6 度）だけが飛び離れている
TOO_FAR_ABOVE_MEAN = 12.0
DIM = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
ELEMENTS = {"TMAX": "tmax", "TMIN": "tmin", "PRCP": "prcp", "TAVG": "tavg", "DP01": "days", "TSUN": "sun"}
REQUIRED = ("tmax", "tmin", "prcp")


def distance(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


def read_csv(path: Path) -> dict:
    """{(ID, 地点名, 緯度, 経度): 行}。国名にコンマが入る行は列がずれるので、値と位置は後ろと前の両方から数える。"""
    out = {}
    with path.open(encoding="utf-8", errors="replace", newline="") as f:
        rows = csv.reader(f)
        next(rows)
        for r in rows:
            r = [x.strip() for x in r]
            if len(r) < 22:
                continue
            lat, lon = float(r[4]), float(r[5])
            name, country = r[-14], ",".join(r[7:-14])
            values = [None if float(x) == MISSING else float(x) for x in r[-13:-1]]
            out[(r[2], name, lat, lon)] = {"name": name, "country": country, "lat": lat, "lon": lon,
                                           "elev": float(r[6]), "values": values}
    return out


def read_stations(folder: Path) -> tuple[dict, list[list]]:
    """(使える地点, 除いた物の一覧 [地点, 国, 要素, 理由])。"""
    data = {key: read_csv(folder / f"wmo_normals_9120_{elem}.csv") for elem, key in ELEMENTS.items()}
    stations, excluded = {}, []

    def out(s, what, why):
        excluded.append([s["name"], s["country"], what, why])

    for key, row in data["tmax"].items():
        if key not in data["tmin"] or key not in data["prcp"]:
            continue
        s = {k: row[k] for k in ("name", "country", "lat", "lon", "elev")}
        for elem in ELEMENTS.values():
            if key in data[elem]:
                s[elem] = data[elem][key]["values"]
        if any(None in s[e] for e in REQUIRED):
            continue                                    # 3 要素がそろわない（一覧には出さない）
        if not (abs(s["lat"]) <= 90 and abs(s["lon"]) <= 180):
            out(s, "全部", f'緯度経度が範囲の外 {s["lat"]}, {s["lon"]}')
        elif any(not -90 <= v <= 55 for v in s["tmax"] + s["tmin"]):
            out(s, "全部", "気温が範囲の外")
        elif any(h < lo for h, lo in zip(s["tmax"], s["tmin"])):
            out(s, "全部", "最高が最低より低い月がある")
        elif any(not 0 <= v <= 3000 for v in s["prcp"]):
            out(s, "全部", "降水量が範囲の外")
        else:
            stations[key] = s
            continue

    for key, s in list(stations.items()):
        why = EXTREME_COUNTRIES.get(s["country"])
        mean = s.get("tavg")
        if not why:
            if mean and None not in mean and sum(h - m for h, m in zip(s["tmax"], mean)) / 12 > TOO_FAR_ABOVE_MEAN:
                out(s, "全部", "最高が平均気温から離れすぎている（月の極値と見られる）")
                del stations[key]
            continue
        if mean is None or None in mean or sum(h - m for h, m in zip(s["tmax"], mean)) / 12 > EXTREME_ABOVE_MEAN:
            out(s, "全部", f"最高・最低が月平均でなく極値に近い（{s['country']}: {why}）")
            del stations[key]

    # 同じ緯度経度で値の違う地点は、どちらの位置が正しいか分からない
    at = {}
    for key, s in stations.items():
        at.setdefault((s["lat"], s["lon"]), []).append(key)
    for keys in at.values():
        if len(keys) > 1 and len({tuple(stations[k]["tmax"]) for k in keys}) > 1:
            for k in keys:
                out(stations[k], "全部", "別の地点と緯度経度が同じで、値が違う")
                del stations[k]

    # 必須でない要素のおかしい値は、その要素だけ除く
    for s in stations.values():
        if "tavg" in s and any(v is not None and not lo - 0.5 <= v <= hi + 0.5
                               for v, hi, lo in zip(s["tavg"], s["tmax"], s["tmin"])):
            out(s, "平均気温", "最低〜最高の外の月がある")
            del s["tavg"]
        for elem, label, top in (("days", "降水日数", DIM), ("sun", "日照時間", [d * 24 for d in DIM])):
            if elem in s and any(v is not None and not 0 <= v <= t for v, t in zip(s[elem], top)):
                out(s, label, "範囲の外の月がある")
                del s[elem]
    return stations, excluded


def wwis_block(entry: dict) -> dict | None:
    """climate.json の 1 都市 → {tmax, tmin, prcp, days?}。最高・最低・降水量がそろわなければ None。"""
    names = {"平均最高気温 °C": "tmax", "平均最低気温 °C": "tmin", "平均降水量 (mm)": "prcp", "平均降水日数": "days"}
    got = {names[s["name"]]: s["data"] for s in entry["series"] if s["name"] in names}
    if any(k not in got or len(got[k]) != 12 or not all(isinstance(v, (int, float)) for v in got[k])
           for k in REQUIRED):
        return None
    if any(h < lo for h, lo in zip(got["tmax"], got["tmin"])):
        return None
    if "days" in got and len(got["days"]) != 12:
        del got["days"]
    return got


def link(places: list[list], stations: dict, wwis: dict, wmo_of: dict) -> tuple[dict, dict, dict, list]:
    """(地点 → 結び先, 使った地点, 使った古い統計, 見る一覧の行)。places は travel_places の行。"""
    order = sorted(stations, key=lambda k: stations[k]["lat"])
    links, used, old, review = {}, {}, {}, []
    lats = [stations[k]["lat"] for k in order]
    for p in places:
        pid, name, lat, lon, timej = p[0], p[1] or p[2], p[7], p[8], p[12]
        band = order[bisect.bisect_left(lats, lat - 0.3):bisect.bisect_right(lats, lat + 0.3)]
        best = min(((distance((lat, lon), (stations[k]["lat"], stations[k]["lon"])), k) for k in band),
                   default=None)
        entry = {}
        info = wwis.get(wmo_of.get(timej) or "")
        if info and (info.get("url") or "").startswith("http"):
            entry["agency"] = [info.get("institute") or "", info["url"]]
        if best and best[0] <= KM:
            d, key = best
            sid = f'{stations[key]["country"]}/{key[0]}/{key[1]}'
            used[sid] = stations[key]
            entry.update(s=sid, km=round(d, 1))
            flag = "都市の標高が不明・地点が高い" if stations[key]["elev"] >= REVIEW_HEIGHT_M else "都市の標高が不明"
            review.append([pid, name, sid, stations[key]["country"], f"{d:.1f}", f'{stations[key]["elev"]:.0f}', flag])
        elif info and (block := wwis_block(info)):
            wmo = wmo_of[timej]
            old[wmo] = {**block, "city": info.get("city_name", ""), "institute": info.get("institute") or "",
                        "url": info.get("url") or ""}
            entry["w"] = wmo
            review.append([pid, name, "WWIS " + wmo, info.get("city_name", ""), "", "", "期間不明"])
        if "s" in entry or "w" in entry:               # 統計が無ければ、機関名だけを残さない
            links[pid] = entry
    return links, used, old, review


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("normals", type=Path, help="wmo_normals_9120_*.csv のあるフォルダ")
    ap.add_argument("climate", type=Path, help="worldtime-web の data/climate.json")
    ap.add_argument("locations", type=Path, help="worldtime-web の data/locations.json")
    ap.add_argument("--places", type=Path, default=MASTER / "travel_places.json")
    ap.add_argument("--out", type=Path, default=MASTER)
    args = ap.parse_args()
    stations, excluded = read_stations(args.normals)
    wwis = json.loads(args.climate.read_text(encoding="utf-8"))
    wmo_of = {loc["id"]: loc.get("wmo", "") for loc in json.loads(args.locations.read_text(encoding="utf-8"))}
    places = json.loads(args.places.read_text(encoding="utf-8"))["places"]
    links, used, old, review = link(places, stations, wwis, wmo_of)
    doc = {"_meta": {"format": {
        "places": "地点の id（travel_places.json）→ {s: stations の鍵, km: 都市からの距離} か {w: wwis の鍵}。"
                  "agency: [機関名, URL]。id が無い都市は統計なし（近い都市で代えない）",
        "stations": "WMO 平年値 1991〜2020。期間は 1991〜2020。name は地点名、elev は標高 m",
        "wwis": "WMO World Weather Information Service。期間は不明。institute は出典の機関",
        "values": "12 か月の配列。tmax tmin tavg は ℃、prcp は mm、days は降水日数（平年値は 1 mm 以上の日。"
                  "WWIS の数え方は機関による）、sun は日照時間。無い月は null"},
        "sources": [
        "WMO Climatological Standard Normals 1991-2020, NOAA NCEI Accession 0253808, https://doi.org/10.25921/800j-vn07",
        "WMO World Weather Information Service, https://worldweather.wmo.int/"], "excluded": excluded},
        "places": links,
        "stations": {k: {kk: vv for kk, vv in v.items() if kk not in ("lat", "lon")} for k, v in used.items()},
        "wwis": old}
    (args.out / "world_climate.json").write_text(
        json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    with (args.out / "world_climate_links.tsv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["place", "name", "station", "country", "km", "station_m", "note"])
        w.writerows(review)
    n_new = sum("s" in v for v in links.values())
    print(f"地点 {len(places)}: 平年値 1991〜2020 に結んだ {n_new}、古い統計 {sum('w' in v for v in links.values())}、"
          f"統計なし {len(places) - n_new - sum('w' in v for v in links.values())}。使った地点 {len(used)}、"
          f"除いた {len(excluded)}")


if __name__ == "__main__":
    main()
