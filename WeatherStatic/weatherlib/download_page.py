# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""/data/download/「気象データのダウンロード」に並べる中身。

公開する側（public/data/）にあるファイルだけを出す。リンクは頁の HTML に書くので、
スクリプトが無くても落とせる（地点を探すところだけがスクリプト）。
"""
from __future__ import annotations

import json
from pathlib import Path

RECENT_YEARS = 10       # 開いて見せる年の数。前は年代ごとに畳む


def _read(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def short_size(n: int) -> str:
    """ボタンの中に書く大きさ。"""
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f}MB"
    return f"{max(1, round(n / 1024))}KB"


def _file(data: Path, rel: str) -> dict | None:
    try:
        n = (data / rel).stat().st_size
    except OSError:
        return None
    return {"url": f"/data/{rel}", "size": short_size(n)}


def month_years(data: Path) -> list[dict]:
    """全国の日別値。新しい年から、1 行 = 1 年。"""
    counts = (_read(data / "daily" / "months" / "index.json") or {}).get("years", {})
    out = []
    for y in sorted(counts, reverse=True):
        months = [{"m": m, "xlsx": _file(data, f"daily/months/{y}-{m:02d}.xlsx"),
                   "nc": _file(data, f"daily/months/{y}-{m:02d}.nc")} for m in range(1, 13)]
        el = counts[y].get("elements", {})
        out.append({"year": int(y), "months": months, "nc": _file(data, f"daily/years/{y}.nc"),
                    "temp": max(el.get("tmax", 0), el.get("tmin", 0), el.get("tavg", 0)),
                    "precip": el.get("precip", 0), "sun": el.get("sun", 0)})
    return out


def split_years(years: list[dict]) -> tuple[list[dict], list[tuple[str, list[dict]]]]:
    """(開いて見せる年, (年代の見出し, 年) の並び)。"""
    old: dict[int, list] = {}
    for y in years[RECENT_YEARS:]:
        old.setdefault(y["year"] // 10 * 10, []).append(y)
    return years[:RECENT_YEARS], [(f"{d}年代", v) for d, v in sorted(old.items(), reverse=True)]


def ten_minute_years(data: Path) -> list[dict]:
    """アメダスの半月ごとのファイル。kinds は (見出し, 年ごとの半月の並び)。"""
    index = _read(data / "amedas" / "index.json") or {}
    out = []
    for key, title in (("archive", "10 分ごと"), ("hourly", "毎正時だけ")):
        years: dict[str, list] = {}
        for a in sorted(index.get(key, []), key=lambda a: a["start"]):
            f = _file(data, f"amedas/{a['path']}")
            if not f:
                continue
            first, last = a["start"], a["end"]
            label = f"{int(first[5:7])}/{int(first[8:10])}〜{int(last[8:10])}"
            years.setdefault(first[:4], []).append({**f, "label": label})
        if years:
            out.append({"title": title, "years": sorted(years.items(), reverse=True)})
    return out


def station_rows(data: Path, hourly_base: str) -> list[list]:
    """地点を探すところが読む一覧: [番号, 名前, よみ, 府県, 観測中, 最初の日, 最後の日, NetCDF, Excel]。"""
    stations = (_read(data / "daily" / "stations.json") or {}).get("stations", [])
    pref_of = {s["prec_no"]: s["pref"] for s in stations if s.get("prec_no") and s.get("pref")}
    rows = []
    for s in sorted(stations, key=lambda s: (s.get("kana") or s.get("name") or "")):
        code = s["code"]
        nc = _file(data, f"daily/stations/{code}.nc")
        xlsx = _file(data, f"daily/stations/{code}.xlsx")
        if not nc and not xlsx:
            continue
        rows.append([code, s.get("name") or str(code), s.get("kana") or "",
                     s.get("pref") or pref_of.get(s.get("prec_no")) or "", 1 if s.get("active") else 0,
                     s.get("first") or "", s.get("last") or "", nc and nc["size"], xlsx and xlsx["size"]])
    return rows


def others(data: Path) -> list[dict]:
    """ほかのファイル。1 行に 1 つの中身。"""
    out = []
    for title, note, files in (
        ("平年値（1991〜2020年）", "月・年・日",
         (("Excel", "normals/normals.xlsx"), ("NetCDF", "normals/normals.nc"), ("Parquet（日別）", "normals/daily.parquet"))),
        ("時刻別の気温の平年", "当サイトの推定。気象庁の平年値ではありません",
         (("NetCDF", "normals/hourly.nc"), ("Parquet", "normals/hourly.parquet"))),
        ("観測所の一覧", "番号・名前・位置・データの有無",
         (("Excel", "stations.xlsx"), ("JSON", "stations.json"))),
        ("いまの値", "全地点の最新の観測。10 分ごと", (("JSON", "amedas-latest.json"),)),
    ):
        got = [{**f, "label": label} for label, rel in files if (f := _file(data, rel))]
        if got:
            out.append({"title": title, "note": note, "files": got})
    return out


def context(public: Path, hourly_base: str = "") -> dict:
    data = public / "data"
    years = month_years(data)
    recent, decades = split_years(years)
    stations = station_rows(data, hourly_base)
    return {
        "recent": recent, "decades": decades,
        "has_month_xlsx": any(m["xlsx"] for y in years for m in y["months"]),
        "has_xlsx": any(m["xlsx"] for y in years for m in y["months"]) or any(r[8] for r in stations),
        "ten_minute": ten_minute_years(data),
        "stations": stations,
        "others": others(data),
        "has_parquet": any((data / "daily" / "years").glob("*.parquet")),
        "pages": {k: (data / k / "index.html").is_file() for k in ("daily", "amedas", "normals", "custom")},
    }
