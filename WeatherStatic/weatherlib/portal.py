"""「データ」の入口: catalog.json・llms.txt・.md・JSON-LD と、/data/ の頁に渡す内容を作る。

説明は weatherlib/datasets.py の定義から、数（期間・地点数・大きさ・最終更新）は
**出力（public/data/）にある実物**から取る。ここでは手書きの説明を足さない。
無いファイルは一覧に出さず、ファイルの無いデータセットは丸ごと出さない（どこからもリンクしない）。
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from weatherlib import datasets

JST = timezone(timedelta(hours=9))
SAMPLE_ROWS = 5
ELEMENT_JA = {"tmax": "最高気温", "tmin": "最低気温", "tavg": "平均気温", "precip": "降水量", "sun": "日照時間"}
EXAMPLE_STATIONS = (47662, 47895, 47412)      # llms.txt に番号の例として出す（一覧にあるものだけ）


def _json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def size_text(n: int | None) -> str:
    if n is None:
        return ""
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


def _file(data: Path, rel: str, desc: str, fmt: str) -> dict | None:
    """1 本のファイル。無ければ None。"""
    p = data / rel
    if not p.is_file():
        return None
    return {"description": desc, "url": datasets.data_url(rel), "path": rel, "format": fmt,
            "bytes": p.stat().st_size, "size": size_text(p.stat().st_size)}


def _family(data: Path, pattern: str, template: str, desc: str, fmt: str, example: str | None = None) -> dict | None:
    """同じ形のファイルの集まり（{code} などを含む URL）。1 本も無ければ None。"""
    files = [p for p in data.glob(pattern) if p.is_file()]
    if not files:
        return None
    ex = example if example and (data / example).is_file() else files[0].relative_to(data).as_posix()
    biggest = max(p.stat().st_size for p in files)
    return {"description": desc, "url_template": datasets.data_url(template), "path": ex,
            "example": datasets.data_url(ex), "format": fmt, "count": len(files),
            "bytes_max": biggest, "size": f"{len(files):,} 本、1 本は最大 {size_text(biggest)}"}


def _csv_head(path: Path, keep=None, limit: int = SAMPLE_ROWS, tail: bool = False):
    """CSV（.gz も）の列名と見本の行。"""
    if not path.is_file():
        return None
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        head = next(r, None)
        if head is None:
            return None
        if tail:
            rows = list(r)[-limit:]
        else:
            rows = []
            for row in r:
                if keep is None or keep(dict(zip(head, row))):
                    rows.append(row)
                    if len(rows) >= limit:
                        break
    return {"columns": head, "rows": rows} if rows else None


def _trim(sample, columns):
    """見本は、意味が分かる列だけにする（全部の列は列の表にある）。"""
    if not sample:
        return None
    ix = [sample["columns"].index(c) for c in columns if c in sample["columns"]]
    return {"columns": [sample["columns"][i] for i in ix], "rows": [[r[i] for i in ix] for r in sample["rows"]]}


# ---------------------------------------------------------------- データセットごとの実物

def _daily(data: Path, ctx: dict) -> dict | None:
    man = _json(data / "daily" / "manifest.json")
    st = _json(data / "daily" / "stations.json")
    if not man or not st:
        return None
    code = ctx["code"]
    files = [
        _family(data, "daily/months/*.nc", "daily/months/{yyyy}-{mm}.nc", "月ごと（全地点 × 1 か月）", "NetCDF",
                f"daily/months/{ctx['month']}.nc"),
        _family(data, "daily/stations/*.nc", "daily/stations/{code}.nc", "地点ごと（1 地点 × 全期間）", "NetCDF",
                f"daily/stations/{code}.nc"),
        _family(data, "daily/years/*.nc", "daily/years/{year}.nc", "年ごと（全地点 × 1 年）", "NetCDF",
                f"daily/years/{ctx['year']}.nc"),
        _family(data, "daily/years/*.parquet", "daily/years/{year}.parquet", "年ごと（全地点 × 1 年）",
                "Parquet", f"daily/years/{ctx['year']}.parquet"),
        _family(data, "daily/months/*.xlsx", "daily/months/{yyyy}-{mm}.xlsx", "月ごと（人が開く用）", "Excel",
                f"daily/months/{ctx['month']}.xlsx"),
        _family(data, "daily/stations/*.xlsx", "daily/stations/{code}.xlsx", "地点ごと（人が開く用）", "Excel",
                f"daily/stations/{code}.xlsx"),
        _file(data, "daily/stations.json", "日別値のある地点の一覧（平年値の有無や項目ごとの始まりは、上の階の stations.json）", "JSON"),
        _file(data, "daily/manifest.json", "ファイルの一覧（大きさ・sha256）", "JSON"),
    ]
    first, _, last = man["coverage"].partition("..")
    stations = st["stations"]
    active = sum(1 for s in stations if s.get("active"))
    elements = (ctx["stations_meta"] or {}).get("elements")
    return {
        "files": [f for f in files if f], "period": f"{first}/{last}", "last_data": last,
        "stations": len(stations),
        "facts": [("期間", f"{first} 〜 {last}（地点と項目で違います）"),
                  ("地点数", f"{len(stations):,}（うち廃止 {len(stations) - active:,}）")],
        "elements": [{"id": k, "name": ELEMENT_JA[k], **v} for k, v in elements.items()] if elements else [],
        "sample": _trim(_csv_head(data / "daily" / "stations" / f"{code}.csv.gz", tail=True),
                        ["date", "station_code", "station_name", "tmax", "tmin", "precip", "sun", "tmax_q"]),
    }


def _normals_sample(path: Path, code: int):
    """normals.nc の月別の値を、見本の表にする（地点が無ければ最初の地点）。"""
    if not path.is_file():
        return None
    import netCDF4
    with netCDF4.Dataset(path) as ds:
        codes = ds["station_code"][:].tolist()
        i = codes.index(code) if code in codes else 0
        names = ["tavg", "tmax", "tmin", "precip"]
        values = {n: ds[f"{n}_month"][i].tolist() for n in names}      # 欠測は None
        rows = [[str(codes[i]), str(ds["station_name"][i]), str(m + 1),
                 *("" if values[n][m] is None else f"{values[n][m]:.1f}" for n in names)]
                for m in range(SAMPLE_ROWS)]
    return {"columns": ["station_code", "station_name", "month", *names], "rows": rows}


def _normals(data: Path, ctx: dict) -> dict | None:
    meta = ctx["normals_meta"]
    files = [
        _file(data, "normals/normals.nc", "月・年・日別（地点ごと）", "NetCDF"),
        _file(data, "normals/normals.xlsx", "月・年・日別（人が開く用）", "Excel"),
        _file(data, "normals/daily.parquet", "日別（地点 × 月日）", "Parquet"),
    ]
    files = [f for f in files if f]
    if not files or not meta:
        return None
    feb = ("2 月 29 日の行は、元の平年値に値がある地点にだけあります。" if meta.get("feb29_rows")
           else "2 月 29 日の行はありません（元の平年値に値が無いため）。")
    return {
        "files": files, "period": "1991-01-01/2020-12-31", "stations": meta["stations"],
        "facts": [("統計期間", "1991〜2020 年の 30 年"), ("地点数", f"{meta['stations']:,}"),
                  ("項目ごとの地点数", "、".join(f"{ELEMENT_JA[k]} {v:,}" for k, v in meta["elements"].items()))],
        "extra_notes": [feb],
        "sample": _normals_sample(data / "normals" / "normals.nc", ctx["code"]),
    }


def _normals_hourly(data: Path, ctx: dict) -> dict | None:
    meta = ctx["normals_meta"]
    f = _file(data, "normals/hourly.parquet", "地点 × 月日の 24 時間（当サイトの推定）", "Parquet")
    if not f or not meta or not meta.get("hourly_stations"):
        return None
    plans = meta["hourly_plans"]
    how = [t for t, n in ((f"全日から推定 {plans['all_days']:,} 地点", plans["all_days"]),
                          (f"標本の日から推定 {plans['sample_days']:,} 地点", plans["sample_days"])) if n]
    row = meta.get("hourly_sample")
    sample = None
    if row:
        cols = datasets.names(datasets.NORMALS_HOURLY_COLUMNS)
        pick = ["station_code", "station_name", "month", "day", "h06", "h09", "h12", "h15", "h18"]
        sample = _trim({"columns": cols, "rows": [["" if v is None else str(v) for v in row]]}, pick)
    nc = _file(data, "normals/hourly.nc", "同じ内容の NetCDF", "NetCDF")
    return {"files": [x for x in (nc, f) if x], "period": "1991-01-01/2020-12-31", "stations": meta["hourly_stations"],
            "facts": [("もとの期間", "1991〜2020 年"), ("地点数", f"{meta['hourly_stations']:,}"),
                      ("求め方の内訳", "、".join(how))],
            "sample": sample}


def _amedas(data: Path, ctx: dict) -> dict | None:
    ix = _json(data / "amedas" / "index.json")
    if not ix or not ix.get("archive"):
        return None
    files = [
        _family(data, "amedas/archive/*/*.nc", "amedas/archive/{year}/{month}-{half}.nc", "10 分値（半月ごと。half は 1 か 2）", "NetCDF"),
        _family(data, "amedas/hourly/*/*.nc", "amedas/hourly/{year}/{month}-{half}.nc", "毎正時の値だけ（半月ごと）", "NetCDF"),
        _family(data, "amedas/daily/*/*.nc", "amedas/daily/{year}/{month}.nc", "最大瞬間風速などの日別（月ごと）", "NetCDF"),
        _file(data, "amedas/index.json", "ファイルの一覧と、抜けている期間", "JSON"),
        _file(data, "amedas/station/index.json", "アメダス番号と地点の対応", "JSON"),
    ]
    first = min(a["start"] for a in ix["archive"])
    last = max(a["end"] for a in ix["archive"])
    n = ix.get("stations")
    facts = [("期間", f"{first} 〜 {last}（抜けている期間 {len(ix.get('missing_periods', []))}）")]
    if n:
        facts.append(("地点数", f"{n:,}"))
    cols = [{"name": v["name"], "type": "", "unit": v["units"],
             "meaning": datasets.AMEDAS_VARIABLES.get(v["name"], v["name"]) + f"（格納値 × {v['scale']}）",
             "missing": "欠測"} for v in ix.get("variables", [])]
    return {"files": [f for f in files if f], "period": f"{first}/{last}", "last_data": last,
            "stations": n, "facts": facts, "columns": cols, "sample": ix.get("sample")}


def _latest(data: Path, ctx: dict) -> dict | None:
    j = _json(data / "amedas-latest.json")
    if not j or not j.get("stations"):
        return None
    fields = j["fields"]
    keys = [k for k in (ctx["amedas_no"],) if k in j["stations"]]
    keys += [k for k in j["stations"] if k not in keys][:SAMPLE_ROWS - len(keys)]
    cols = ["amedas", "name", "temp", "tmax", "tmin", "precip1h"]
    rows = []
    for k in keys:
        r = dict(zip(fields, j["stations"][k]))
        rows.append([k, *("" if r.get(c) is None else str(r.get(c)) for c in cols[1:])])
    return {"files": [_file(data, "amedas-latest.json", "全地点の最新の値", "JSON")],
            "stations": len(j["stations"]), "last_data": j["time"],
            "facts": [("地点数", f"{len(j['stations']):,}"), ("観測の時刻", "ファイルの time（日本時間）")],
            "sample": {"columns": cols, "rows": rows}}


def _station_sample(path: Path):
    stations = (_json(path) or {}).get("stations") or []
    cols = ["station_code", "amedas", "name", "pref", "first", "last", "has_normals"]
    rows = [["" if s.get(c) is None else str(s[c]).lower() if isinstance(s[c], bool) else str(s[c])
             for c in cols] for s in stations[:SAMPLE_ROWS]]
    return {"columns": cols, "rows": rows} if rows else None


def _stations(data: Path, ctx: dict) -> dict | None:
    meta = ctx["stations_meta"]
    f = _file(data, "stations.json", "観測所の一覧（番号の対応、データの有無、項目ごとの最初の日、番号が変わった記録）", "JSON")
    if not f or not meta:
        return None
    files = [f, _file(data, "stations.xlsx", "観測所の一覧（人が開く用）", "Excel"),
             _family(data, "station/*.json", "station/{code}.json",
                     "1 地点の情報・月別の平年値・直近 30 日・日別の記録", "JSON",
                     f"station/{ctx['code']}.json")]
    return {"files": [x for x in files if x], "stations": meta["stations"],
            "facts": [("地点数", f"{meta['stations']:,}（観測中 {meta['active']:,}）"),
                      ("日別値のある地点", f"{meta['with_daily']:,}"),
                      ("平年値のある地点", f"{meta['with_normals']:,}")],
            "sample": _station_sample(data / "stations.json")}


HOURLY_JA = {"temp": "気温", "precip": "降水量", "sun": "日照時間", "wind_speed": "風速", "wind_dir": "風向",
             "humidity": "湿度", "pressure": "気圧"}
HOURLY_INDEX_AGE = 6 * 3600      # R2 の index.json を読み直す間隔（秒）


def _r2_copy(url: str, cache: Path, check, what: str):
    """R2 に置いた一覧の控えを返す。HOURLY_INDEX_AGE より古ければ読み直し、読めないときは前の控え。
    それも無ければ None。check が例外を出す中身は、控えに入れない。

    作る機械と上げる機械が違うので、手元のファイルではなく、実際に配っているものを読む。"""
    if not cache.is_file() or time.time() - cache.stat().st_mtime > HOURLY_INDEX_AGE:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "weather-site-build"})
            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read()
            check(json.loads(raw))
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_name(f".{cache.name}.tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, cache)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            print(f"  [data] 時別の{what}を読めませんでした（前の控えを使います）: {e!r}")
    return _json(cache)


def hourly_index(base: str, cache: Path) -> dict | None:
    """R2 の index.json（CSV の、地点・項目ごとの年の範囲）。読めなければ None（頁は出す）。"""
    if not base:
        return None
    return _r2_copy(f"{base}/index.json", cache, lambda j: j["stations"], "一覧")


def _check_files(raw) -> dict:
    """files.json（export_hourly_files.py）から、頁に使える所だけを取り出す。使える物が無ければ例外。"""
    months = {}
    for ym, v in raw["months"].items():
        if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym) and isinstance(v.get("bytes"), int):
            months[ym] = {"bytes": v["bytes"], "elements": {
                e: n for e, n in v.get("elements", {}).items() if isinstance(n, int)}}
    stations = {}
    for code, v in raw["stations"].items():
        if code.isdigit() and isinstance(v.get("nc"), int):
            # last は「その時刻まで」の値の時刻なので、1 月 1 日 00:00 は前の年
            last = datetime.fromisoformat(v["last"]) - timedelta(hours=1)
            xlsx = v.get("xlsx")
            stations[code] = {"nc": v["nc"], "xlsx": xlsx if isinstance(xlsx, int) else None,
                              "years": (datetime.fromisoformat(v["first"]).year, last.year)}
    if not months or not stations:
        raise ValueError("ファイルが 1 つもありません")
    return {"months": months, "stations": stations}


def hourly_files(base: str, cache: Path) -> dict:
    """R2 に置いた NetCDF と Excel の一覧。base が空か、一度も読めていなければ {}（CSV の案内のまま）。"""
    base = base.rstrip("/")
    if not base:
        return {}
    raw = _r2_copy(f"{base}/files.json", cache, _check_files, "ファイルの一覧")
    try:
        return _check_files(raw)
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def hourly_elements(files: dict) -> dict[str, tuple[int, int, int]]:
    """NetCDF にある項目 → (最初の年, 最後の年, いちばん多い月の地点数)。datasets の順。"""
    got: dict[str, tuple[int, int, int]] = {}
    for ym, v in files["months"].items():
        y = int(ym[:4])
        for e, n in v["elements"].items():
            y0, y1, most = got.get(e, (y, y, 0))
            got[e] = (min(y0, y), max(y1, y), max(most, n))
    order = list(HOURLY_JA)
    return {e: got[e] for e in sorted(got, key=lambda e: order.index(e) if e in order else len(order))}


def hourly_facts(index: dict | None) -> list[tuple[str, str]]:
    """項目ごとの、年の範囲と地点数。"""
    got: dict[str, list] = {}
    for years in ((index or {}).get("stations") or {}).values():
        for e, spans in years.items():
            if spans:
                got.setdefault(e, []).append((spans[0][0], spans[-1][1]))
    if not got:
        return [("期間・地点数", "地点と項目で違います（index.json）")]
    # いちばん多い範囲を書く。1 地点だけ長く取れているときに、全体がそうだと読まれないため
    out = []
    for e, v in got.items():
        (y0, y1), n = max(((s, v.count(s)) for s in set(v)), key=lambda x: (x[1], x[0]))
        more = f"、ほか {len(v) - n:,} 地点は年が違う" if n < len(v) else ""
        out.append((HOURLY_JA.get(e, e), f"{y0}〜{y1} 年 {n:,} 地点{more}"))
    return out


def _hourly_family(base: str, rel: str, sizes: dict, example: str, desc: str, fmt: str) -> dict:
    """R2 にある同じ形のファイルの集まり。sizes は 鍵（年月・地点番号）→ 大きさ。"""
    template = rel.replace("*", "{yyyy}-{mm}" if rel.startswith("months/") else "{code}")
    biggest = max(sizes.values())
    return {"description": desc, "url_template": f"{base}/{template}",
            "example": f"{base}/{rel.replace('*', example)}", "example_bytes": sizes[example], "format": fmt,
            "count": len(sizes), "bytes_max": biggest, "size": f"{len(sizes):,} 本、1 本は最大 {size_text(biggest)}"}


def _hourly_netcdf(base: str, ctx: dict) -> dict:
    listed = ctx["hourly_files"]
    months, stations = listed["months"], listed["stations"]
    elements = hourly_elements(listed)
    xlsx = {c: s["xlsx"] for c, s in stations.items() if s["xlsx"]}
    files = [
        _hourly_family(base, "months/*.nc", {k: v["bytes"] for k, v in months.items()}, ctx["h_ym"],
                       "月ごと（全地点 × 1 か月）", "NetCDF"),
        _hourly_family(base, "stations/*.nc", {c: s["nc"] for c, s in stations.items()}, ctx["h_station"],
                       "地点ごと（1 地点 × 全期間）", "NetCDF"),
    ]
    if xlsx:
        ex = ctx["h_station"] if ctx["h_station"] in xlsx else min(xlsx, key=int)
        files.append(_hourly_family(base, "stations/*.xlsx", xlsx, ex, "地点ごと（人が開く用）", "Excel"))
    files += [
        {"description": "どのファイルがあるか（大きさ・期間・項目ごとの地点の数）", "url": f"{base}/files.json",
         "format": "JSON", "size": ""},
        {"description": "地点・項目ごとの、値がある年の範囲", "url": f"{base}/index.json", "format": "JSON", "size": ""}]
    facts = [(HOURLY_JA.get(e, e), f"{y0}〜{y1} 年、{n:,} 地点") for e, (y0, y1, n) in elements.items()]
    first = min((y0 for y0, _, _ in elements.values()), default=None)
    last = max((y1 for _, y1, _ in elements.values()), default=None)
    return {"files": files, "facts": facts + [("地点ごとのファイル", f"{len(stations):,} 地点")],
            "stations": len(stations), "columns": datasets.hourly_nc_columns(list(elements)), "sample": None,
            **({"period": f"{first}-01-01/{last}-12-31"} if first else {})}


def _hourly(data: Path, ctx: dict) -> dict | None:
    base = ctx["hourly_base"]
    if not base:
        return None
    if ctx["hourly_files"]:
        return _hourly_netcdf(base, ctx)
    # files.json がまだ一度も読めていない: CSV の案内
    try:
        import export_hourly
        columns = export_hourly.column_docs()
    except Exception:
        return None
    return {"files": [
        {"description": "地点・項目ごとの、値がある年の範囲", "url": f"{base}/index.json", "format": "JSON", "size": ""},
        {"description": "1 地点 × 1 年", "url_template": f"{base}/{{code}}/{{year}}.csv.gz", "format": "CSV（gzip）",
         "size": ""}],
        "facts": hourly_facts(ctx["hourly_index"]),
        "columns": [{**c, "type": ""} for c in columns], "sample": None}


_COLLECT = {"daily": _daily, "normals": _normals, "normals-hourly": _normals_hourly,
            "amedas-10min": _amedas, "latest": _latest, "stations": _stations, "hourly": _hourly}


def context(public: Path, dist: Path, hourly_base: str, listed: dict | None = None) -> dict:
    """例のコードに入れる実物の値（地点番号・年・ファイル）。"""
    data = public / "data"
    csvs = sorted(p.name[:-7] for p in (data / "daily" / "stations").glob("*.csv.gz"))
    code = 47662 if "47662" in csvs or not csvs else int(csvs[0])
    years = sorted(int(p.stem) for p in (data / "daily" / "years").glob("*.parquet"))
    man = _json(data / "daily" / "manifest.json") or {}
    end_year = int(man.get("coverage", "..0000").split("..")[1][:4] or 0)
    year = max((y for y in years if y < end_year), default=years[-1] if years else end_year - 1)
    complete = [y for y in years if y <= year]
    nm = _json(dist / "normals" / "meta.json")
    index = hourly_index(hourly_base.rstrip("/"), dist / "hourly_index.json")
    if listed is None:
        listed = hourly_files(hourly_base, dist / "hourly_files.json")
    hs, hm = (listed or {}).get("stations", {}), sorted((listed or {}).get("months", {}))
    # 時別の例の地点と月: 東京と、いちばん新しい 7 月（無ければ、あるうちの最初の地点・最新の月）
    h_station = "47662" if "47662" in hs else min(hs, key=int, default="")
    h_ym = ([m for m in hm if m.endswith("-07")] or hm or [""])[-1]
    am = _json(data / "amedas" / "index.json") or {}
    archive = sorted(am.get("archive", []), key=lambda a: a["start"])
    am_st = (_json(data / "amedas" / "station" / "index.json") or {}).get("stations", {})
    # 月ごとのファイルの例: 上の年の 7 月。無ければ、あるうちでいちばん新しい月
    months = sorted(p.stem for p in (data / "daily" / "months").glob("*.nc"))
    month = f"{year}-07" if f"{year}-07" in months or not months else months[-1]
    observed = (_json(data / "stations.json") or {}).get("stations", [])
    pref = next((s.get("pref") for s in observed if s.get("station_code") == code), None) or "東京都"
    return {
        "month": month, "pref": pref,
        "data": datasets.DATA_BASE, "code": code, "year": year,
        "year0": complete[-10:][0] if complete else year, "year1": year + 1,
        "hourly_code": ((nm or {}).get("hourly_sample") or [code])[0],
        "amedas_path": f"amedas/{archive[-1]['path']}" if archive else "",
        "amedas_no": "44132" if "44132" in am_st or not am_st else sorted(am_st)[0],
        "normals_meta": nm, "stations_meta": _json(dist / "stations" / "meta.json"),
        "hourly_base": hourly_base.rstrip("/"), "hourly_index": index,
        "hourly_files": listed if hourly_base else {}, "h_station": h_station, "h_ym": h_ym,
        "hourly_year": next((spans[-1][1] for spans in ((index or {}).get("stations", {})
                             .get(str(code)) or {}).values() if spans), 2020),
    }


def collect(public: Path, dist: Path, hourly_base: str = "", listed: dict | None = None) -> list[dict]:
    """出せるデータセットの一覧（定義 ＋ 実物の数）。頁も catalog も llms.txt も、これから作る。"""
    ctx = context(public, dist, hourly_base, listed)
    data = public / "data"
    out = []
    for d in datasets.DATASETS:
        real = _COLLECT[d["id"]](data, ctx)
        if not real:
            continue
        if d["id"] == "hourly" and not ctx["hourly_files"]:
            d = {**d, **datasets.HOURLY_CSV}
        e = {k: d[k] for k in ("id", "title", "summary", "update", "processing", "citation")}
        e["source"] = {"name": d["source"], "url": datasets.SOURCE_URL}
        e["page"] = f"{datasets.SITE_ORIGIN}/{d['page']}"
        e["markdown"] = f"{datasets.SITE_ORIGIN}/{d['md']}"
        e["md_path"] = d["md"]
        e["page_path"] = "/" + d["page"]
        e["notes"] = list(d["notes"]) + real.pop("extra_notes", [])
        e["columns"] = list(real.pop("columns", None) or d["columns"])
        e["examples"] = [{"title": x["title"], "lang": x["lang"], "code": x["code"].format(**ctx)}
                         for x in d["examples"]]
        e.setdefault("elements", [])
        if d["id"] == "stations":
            e["json_fields"] = [{"name": n, "meaning": m} for n, m in datasets.STATION_JSON_FIELDS]
        e.update(real)
        e.update({k: d[k] for k in ("goal", "task", "fetch_note") if k in d})
        out.append(e)
    # 例が指すファイルが無いデータセットの例は出さない（平年値の Parquet が無いサーバーなど）
    have = {f["path"] for e in out for f in e["files"] if f.get("path")}
    for e in out:
        e["examples"] = [x for x in e["examples"] if _example_ok(x["code"], public, have)]
    return out


def goals(entries: list[dict]) -> list[tuple]:
    """「目的からファイルを選ぶ」の表。データセットの側に goal があれば、そちらの文にする。"""
    own = {e["id"]: e["goal"] for e in entries if e.get("goal")}
    return [(want, i, own.get(i, file)) for want, i, file in datasets.GOALS]


def _example_ok(code: str, public: Path, have: set) -> bool:
    for name in ("normals/hourly.parquet", "normals/daily.parquet", "normals/normals.nc",
                 "stations.json", "station/", "amedas-latest.json"):
        if f"{datasets.DATA_BASE}/{name}" in code or f"{{base}}/{name}" in code:
            if name == "station/":
                if not any((public / "data" / "station").glob("*.json")):
                    return False
            elif not (public / "data" / name).is_file():
                return False
    if ".parquet" in code and "/daily/years" in code and not any((public / "data" / "daily" / "years").glob("*.parquet")):
        return False
    month = re.search(r"daily/months/(\d{4}-\d{2})\.nc", code)
    if month and not (public / "data" / "daily" / "months" / f"{month[1]}.nc").is_file():
        return False
    if "daily/stations/" in code and ".nc" in code and not any((public / "data" / "daily" / "stations").glob("*.nc")):
        return False
    return True


# ---------------------------------------------------------------- catalog.json

def catalog(entries: list[dict]) -> dict:
    def files(e):
        return [{k: f[k] for k in ("description", "url", "url_template", "example", "format", "bytes",
                                   "bytes_max", "count") if k in f} for f in e["files"]]

    return {
        "schema_version": datasets.SCHEMA_VERSION,
        "generated_at": datetime.now(JST).isoformat(timespec="seconds"),
        "name": f"{datasets.SITE_NAME}のデータ",
        "url": f"{datasets.SITE_ORIGIN}/data/",
        "data_base": datasets.DATA_BASE + "/",
        "attribution": datasets.ATTRIBUTION,
        "license": {"name": datasets.LICENSE, "url": datasets.TERMS_URL},
        "disclaimer": datasets.NOT_FOR_SAFETY,
        "conventions": datasets.CONVENTIONS,
        "promises": list(datasets.PROMISES),
        "changes": [{"date": d, "schema_version": v, "text": t} for d, v, t in datasets.CHANGES],
        "datasets": [{
            **{k: e[k] for k in ("id", "title", "summary", "page", "markdown", "update", "processing",
                                 "source", "citation", "notes", "columns", "examples")},
            **{k: e[k] for k in ("period", "stations", "last_data") if e.get(k) is not None},
            **({"elements": e["elements"]} if e["elements"] else {}),
            **({"station_json_fields": e["json_fields"]} if e.get("json_fields") else {}),
            "files": files(e),
        } for e in entries],
    }


# ---------------------------------------------------------------- Markdown

def _cell(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def _table(head, rows) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(_cell(v) for v in r) + " |" for r in rows)]


def element_rows(e: dict) -> list[list]:
    return [[x["name"], f"{x['stations']:,}", x["first"], x["last"],
             f"{x['recent_only']:,} 地点は {x['recent_first']} 以降の値だけ" if x["recent_only"] else ""]
            for x in e["elements"]]


ELEMENT_HEAD = ["項目", "地点数", "最も古い値", "最も新しい値", "最近始まった地点"]


def markdown(e: dict) -> str:
    out = [f"# {e['title']}", "", e["summary"], ""]
    out += [f"- {k}: {v}" for k, v in e["facts"]]
    out += [f"- 更新: {e['update']}", f"- 出どころ: {e['source']['name']}（{e['source']['url']}）",
            f"- 加工: {e['processing']}", "", "## ファイル", ""]
    for f in e["files"]:
        url = f.get("url") or f["url_template"]
        ex = f"（例 {f['example']}）" if f.get("example") else ""
        out.append(f"- {f['description']} [{f['format']}]: `{url}`{ex}" + (f" — {f['size']}" if f.get("size") else ""))
    if e["elements"]:
        out += ["", "## 項目ごとの期間", "", *_table(ELEMENT_HEAD, element_rows(e))]
    if e["columns"]:
        out += ["", "## 列", "", *_table(["列", "意味", "単位", "型", "値がないとき"],
                                        [[c["name"], c["meaning"], c["unit"], c.get("type", ""), c["missing"]]
                                         for c in e["columns"]])]
    if e.get("json_fields"):
        out += ["", "## 1 地点の JSON（station/{code}.json）の中身", "",
                *_table(["鍵", "中身"], [[f["name"], f["meaning"]] for f in e["json_fields"]])]
    out += ["", "## 気を付けること", "", *(f"- {n}" for n in e["notes"])]
    if e.get("sample"):
        out += ["", "## 見本", "", *_table(e["sample"]["columns"], e["sample"]["rows"])]
    for x in e["examples"]:
        out += ["", f"## 例: {x['title']}", "", f"```{x['lang']}", x["code"], "```"]
    out += ["", "## 出典の書き方の例", "", e["citation"], "", "## 利用条件", "",
            f"{datasets.LICENSE}（{datasets.TERMS_URL}）", "", datasets.NOT_FOR_SAFETY, ""]
    return "\n".join(out)


def index_markdown(entries: list[dict]) -> str:
    o = datasets.SITE_ORIGIN
    out = [f"# {datasets.SITE_NAME}のデータ", "",
           "気象庁の観測データを加工して配っています。登録もキーも要りません。", "", "## データの一覧", ""]
    out += [f"- [{e['title']}]({e['markdown']}): {e['summary']}" for e in entries]
    out += ["", "## 共通の決まり", "", *(f"- {v}" for v in datasets.CONVENTIONS.values()),
            "", "## 約束", "", *(f"- {p}" for p in datasets.PROMISES),
            "", "## 変更の記録", "", *(f"- {d}（版 {v}）: {t}" for d, v, t in datasets.CHANGES),
            "", f"機械向けの一覧: {o}/data/catalog.json", "", datasets.NOT_FOR_SAFETY, ""]
    return "\n".join(out)


# ---------------------------------------------------------------- llms.txt

def _url_patterns(entries: list[dict], data: Path) -> list[str]:
    """URL の型と、実在する見本 1 つずつ（大きさつき）。一覧を読まなくても組み立てられるように。"""
    have = {f["url_template"]: f for e in entries for f in e["files"] if f.get("url_template")}

    def one(what: str, template: str) -> str | None:
        f = have.get(datasets.data_url(template))
        if not f:
            return None
        return f"- {what}: {f['url_template']} （例 {f['example']} 、{size_text((data / f['path']).stat().st_size)}）"

    rows = [one("全地点の日別値 × 1 か月", "daily/months/{yyyy}-{mm}.nc"),
            one("1 地点の日別値 × 全期間", "daily/stations/{code}.nc"),
            one("全地点の日別値 × 1 年", "daily/years/{year}.nc"),
            one("全地点の 10 分値 × 半月（half は 1 か 2）", "amedas/archive/{year}/{month}-{half}.nc")]
    normals = data / "normals" / "normals.nc"
    if any(e["id"] == "normals" for e in entries) and normals.is_file():
        rows.append(f"- 全地点の平年値: {datasets.data_url('normals/normals.nc')} （{size_text(normals.stat().st_size)}）")
    for what, suffix in (("全地点の 1 時間ごとの値 × 1 か月", "/months/{yyyy}-{mm}.nc"),
                         ("1 地点の 1 時間ごとの値 × 全期間", "/stations/{code}.nc")):
        rows += [f"- {what}: {url} （例 {f['example']} 、{size_text(f['example_bytes'])}）"
                 for url, f in have.items() if url.endswith(suffix) and "example_bytes" in f]
    rows = [r for r in rows if r]
    if not rows:
        return []
    out = ["## URL の型（年月と番号だけで決まります）", "",
           "コードを動かせるなら NetCDF を使ってください。単位・欠測・出典がファイルの中にあります。", *rows]
    lite = one("URL を開くだけの AI は NetCDF を読めないので、こちら（1 地点の平年値・直近の値・記録）", "station/{code}.json")
    return out + ([lite] if lite else []) + [""]


def llms_txt(entries: list[dict], public: Path) -> str:
    o, by = datasets.SITE_ORIGIN, {e["id"]: e for e in entries}
    data = public / "data"
    out = [f"# {datasets.SITE_NAME}（weather.time-j.net）", "",
           "> 気象庁の観測データ（日本の気温・降水量・日照など）を加工して、ファイルで配る非公式の個人サイト。"
           + ("配るのは観測のデータで、予報は入っていない。" if os.environ.get("WEATHER_CHARTS_BASE", "").strip()
              else "予報は扱わない。")
           + "登録もキーも不要。", "",
           f"- 全部の定義（列・単位・件数・最終更新）: {o}/data/catalog.json",
           f"- 人向けの一覧: {o}/data/ （Markdown: {o}/data/index.md）",
           f"- {datasets.NOT_FOR_SAFETY}", ""]

    out += _url_patterns(entries, data)

    out += ["## 取り方の注意", "",
            "- weather.time-j.net は、Python の標準の User-Agent（Python-urllib）を 403 で断ります。"
            "`pandas.read_csv(url)` はそのままでは失敗するので、"
            '`storage_options={"User-Agent": "my-analysis"}` を付けてください（urllib は headers に指定）。',
            "- weather.time-j.net は Range（部分取得）に対応していません。ファイルは丸ごと取ります。",
            "- NetCDF は丸ごと取ってから、xarray などで開きます。単位・欠測・出典はファイルの中にあります。",
            *(f"- {by[i]['fetch_note']}" for i in by if by[i].get("fetch_note")), ""]

    if "stations" in by:
        ex = []
        for c in EXAMPLE_STATIONS:
            j = _json(data / "station" / f"{c}.json")
            if j:
                ex.append(f"{j['name']} {c}（アメダス番号 {j['amedas']}）")
        out += ["## 地点を選ぶ", "",
                f"- 名前から番号を引く: {datasets.data_url('stations.json')} （stations の中を name で探し、station_code を使う）"]
        if ex:
            out.append(f"- 番号の例: {'、'.join(ex)}")
        if any(f.get("url_template", "").endswith("station/{code}.json") for f in by["stations"]["files"]):
            out.append(f"- 1 地点を 1 回で読む: {datasets.data_url('station/{code}.json')} — "
                       "月別の平年値（normals_monthly.months）、項目ごとの期間（elements）、直近 30 日（recent）、"
                       "日別の最高・最低・降水量の記録（records.tmax_highest.list など）")
        out.append("")

    out += ["## 番号・欠測・品質", ""]
    out += [f"- {v}" for v in datasets.CONVENTIONS.values()]
    out.append("")

    out += ["## ファイル", ""]
    for e in entries:
        out.append(f"### {e['title']}")
        facts = "、".join(f"{k} {v}" for k, v in e["facts"])
        out.append(f"{e['summary']} {facts}。説明と列: {e['markdown']}")
        for f in e["files"]:
            url = f.get("url") or f["url_template"]
            out.append(f"- {url} — {f['description']}")
        if e["id"] == "daily" and e["elements"]:
            late = "、".join(f"{x['name']} {x['recent_only']:,}/{x['stations']:,} 地点（{x['recent_first']} 以降）"
                            for x in e["elements"] if x["recent_only"])
            if late:
                out.append(f"- 注意: 次の項目は、最近の値しか無い地点があります: {late}。")
            out.append("- 変数（NetCDF）: tmax, tmin, tavg, precip, sun, *_q（品質）。次元は station と time。Parquet の列も同じ名前")
        if e["id"] == "hourly" and any(c["name"] == "time_jst" for c in e["columns"]):
            names = ", ".join(c["name"] for c in e["columns"] if c["name"] not in (
                "station_code", "station_name", "lat", "lon", "alt", "time", "time_jst"))
            out.append(f"- 変数（NetCDF）: {names}。次元は station と time。日本時間は time_jst（time は UTC に直して読まれる）")
        if e["id"] == "normals":
            out.append("- 変数（NetCDF）: tavg・tmax・tmin・precip・sun に _month・_year・_day を付けた名前（tavg_month など）")
        out.append("")

    tasks = []
    if "daily" in by:
        tasks.append("ある地点の日ごとの値・日数を数える → daily/stations/{code}.nc を読み、time で絞る。"
                     "「35℃を超えた」は tmax > 35、猛暑日（35℃以上）は tmax >= 35")
    if "hourly" in by:
        tasks.append(by["hourly"]["task"])
    if "daily" in by and "normals" in by:
        tasks.append("ある年の月平均を平年と比べる → daily の tavg を月ごとに平均し、normals/normals.nc の"
                     "同じ地点の tavg_month と引き算する")
    if "normals" in by and "stations" in by:
        tasks.append("平年値を 1 地点だけ知る → station/{code}.json の normals_monthly、または normals/normals.nc")
    if tasks:
        out += ["## よくある調べ方", "", *(f"- {t}" for t in tasks), ""]

    out += ["## 出典の書き方（記事・グラフに使うとき）", "",
            f"- {datasets.CITATION.format(what='日別の観測データ')}",
            "- 「日別の観測データ」の所は、使ったデータ（平年値（1991〜2020年）など）に替える。"
            "気象庁のデータを加工したことを必ず書く。気象庁が作ったかのようには書かない。"]
    if "normals-hourly" in by:
        out.append(f"- {datasets.CITATION_ESTIMATE}")
    out += [f"- 利用条件: {datasets.LICENSE}（{datasets.TERMS_URL}）", ""]
    return "\n".join(out)


# ---------------------------------------------------------------- schema.org

def jsonld_dataset(e: dict) -> dict:
    o = datasets.SITE_ORIGIN
    fmt = {"CSV": "text/csv", "CSV（gzip）": "application/gzip", "JSON": "application/json",
           "Parquet": "application/vnd.apache.parquet", "NetCDF": "application/x-netcdf",
           "Excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    dist = []
    for f in e["files"]:
        url = f.get("url") or f.get("example")          # {code} を含む URL は置けないので、実例を
        if url:
            dist.append({"@type": "DataDownload", "name": f["description"], "contentUrl": url,
                         "encodingFormat": fmt.get(f["format"], f["format"])})
    d = {
        "@context": "https://schema.org/", "@type": "Dataset",
        "@id": f"{e['page']}#{e['id']}", "name": e["title"],
        "description": f"{e['summary']} {e['processing']}",
        "url": e["page"], "inLanguage": "ja", "isAccessibleForFree": True,
        "license": datasets.TERMS_URL,
        "creator": {"@type": "Organization", "name": "AIseed", "url": o + "/about/"},
        "isBasedOn": datasets.SOURCE_URL,
        "creditText": e["citation"],
        "spatialCoverage": {"@type": "Place", "name": "日本"},
        "variableMeasured": [{"@type": "PropertyValue", "name": c["name"], "description": c["meaning"],
                              **({"unitText": c["unit"]} if c["unit"] else {})} for c in e["columns"]],
        "distribution": dist,
    }
    if e.get("period"):
        d["temporalCoverage"] = e["period"]
    return d


def jsonld_catalog(entries: list[dict]) -> dict:
    sets = [jsonld_dataset(e) for e in entries]
    for s in sets:
        del s["@context"]
    return {"@context": "https://schema.org/", "@type": "DataCatalog", "name": f"{datasets.SITE_NAME}のデータ",
            "url": f"{datasets.SITE_ORIGIN}/data/",
            "description": "気象庁の観測データ（気温・降水量・日照・平年値・観測所）を加工して配るデータの一覧。",
            "dataset": sets}


def jsonld_text(obj) -> str:
    """<script> に埋める文字列。"</" で閉じないようにする。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
