#!/usr/bin/env python3
"""平年値（master/normals/・normals_hourly/）を、配布用の表にする（/data/normals/）。

    dist/normals/
      normals.nc             月・年・日（NetCDF）
      hourly.nc              地点 × 月日 × 時。当サイトの推定（NetCDF。気象庁の平年値と混ぜない）
      monthly.csv            地点 × 月
      annual.csv             地点
      daily.csv.gz           地点 × 月日
      daily.parquet          同じ（polars があるとき）
      hourly.parquet         地点 × 月日の 24 時間。当サイトが時別値から計算した推定（polars があるとき）
      meta.json              地点数などの、実物から数えた値（頁と catalog が使う）

平年値は 10 年に一度しか変わらないので、元のファイルの大きさ・更新時刻が同じなら何もしない。
generate.py が別のプロセスとして呼ぶ（失敗しても公開を止めない）。同じ中身なら同じバイト列に
する（gzip の mtime は 0、生成時刻は入れない）ので、Pages へは変わったときだけ上がる。

使い方:
    python export_normals.py [--master master] [--out dist/normals]
"""
from __future__ import annotations

import argparse
import calendar
import csv
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path

from weatherlib import datasets

BASE = Path(__file__).resolve().parent
FORMAT = 2                  # 列や書き方を変えたら上げる
STATE_NAME = ".state.json"
META_NAME = "meta.json"
ELEMS = datasets.NORMAL_ELEMENTS
NC_FORMAT = 1               # NetCDF の書き方を変えたら上げる（CSV・Parquet は作り直さない扱いにできる）
NC_FILL = {"i2": -32768, "i4": -2147483648}
# 要素 → (型, 単位, 英語の名前)。降水量と日照の年の合計は int16 に入らない
NC_ELEMENTS = {"tavg": ("i2", "degC", "daily mean temperature"),
               "tmax": ("i2", "degC", "daily maximum temperature"),
               "tmin": ("i2", "degC", "daily minimum temperature"),
               "precip": ("i4", "mm", "precipitation"),
               "sun": ("i4", "h", "sunshine duration")}


def signature(master: Path) -> str:
    """元のファイル（名前・大きさ・更新時刻）の指紋。中身は読まない。"""
    h = hashlib.sha256(f"{FORMAT}".encode())
    for sub in ("normals", "normals_hourly"):
        for p in sorted((master / sub).glob("*.json")):
            st = p.stat()
            h.update(f"{sub}/{p.name}:{st.st_size}:{st.st_mtime_ns};".encode())
    return h.hexdigest()


def pending(master: Path, out: Path) -> bool:
    if not any((master / "normals").glob("*.json")):
        return False
    try:
        state = json.loads((out / STATE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return (state.get("signature") != signature(master) or state.get("parquet") != have_polars()
            or state.get("netcdf") != NC_FORMAT or not (out / "normals.nc").is_file())


def have_polars() -> bool:
    import importlib.util
    return importlib.util.find_spec("polars") is not None


def tenth(v) -> float | None:
    """0.1 単位の整数 → 値。"""
    return None if v is None else v / 10


def _load(master: Path, sub: str) -> list[dict]:
    files = sorted((master / sub).glob("*.json"), key=lambda p: int(p.stem))
    out = []
    for p in files:
        obj = json.loads(p.read_text(encoding="utf-8"))
        obj["code"] = int(p.stem)
        out.append(obj)
    return out


def monthly_rows(code: int, name: str, nml: dict) -> list[list]:
    """月別の 12 行。全部の要素が空の月は作らない（雨温図の保存ボタンも同じ行を使う）。"""
    mo = nml.get("monthly", {})
    rows = []
    for m in range(12):
        vals = [tenth((mo.get(e) or [None] * 12)[m]) for e in ELEMS]
        if any(v is not None for v in vals):
            rows.append([code, name, m + 1, *vals])
    return rows


def annual_row(code: int, name: str, nml: dict) -> list | None:
    year = nml.get("monthly", {}).get("year", {})
    vals = [tenth(year.get(e)) for e in ELEMS]
    return [code, name, *vals] if any(v is not None for v in vals) else None


def daily_rows(code: int, name: str, nml: dict) -> list[list]:
    """月日ごとの行。2 月 29 日は、元に値があるときだけ出す。"""
    rows = []
    daily = nml.get("daily", {})
    for m in range(1, 13):
        md = daily.get(str(m)) or {}
        if not md:
            continue
        for d in range(1, calendar.monthrange(2024, m)[1] + 1):
            vals = []
            for e in ELEMS:
                arr = md.get(e) or []
                vals.append(tenth(arr[d - 1]) if len(arr) >= d else None)
            if (m, d) == (2, 29) and all(v is None for v in vals):
                continue
            rows.append([code, name, m, d, *vals])
    return rows


def hourly_rows(code: int, name: str, obj: dict) -> list[list]:
    rows = []
    for m in range(1, 13):
        temp = (obj.get("daily", {}).get(str(m)) or {}).get("temp") or []
        for d, vals in enumerate(temp, start=1):
            if vals:            # 標本が足りない日は行を作らない
                rows.append([code, name, m, d, *(tenth(v) for v in vals)])
    return rows


def csv_bytes(columns, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(datasets.names(columns))
    for r in rows:
        w.writerow(["" if v is None else (f"{v:.1f}" if isinstance(v, float) else v) for v in r])
    return buf.getvalue().encode("utf-8")


def parquet_bytes(columns, rows, meta: dict[str, str]) -> bytes:
    import polars as pl
    types = {"int8": pl.Int8, "int32": pl.Int32, "float64": pl.Float64, "string": pl.String}
    schema = {c["name"]: types[c["type"]] for c in columns}
    df = pl.DataFrame(rows, schema=schema, orient="row")
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd", compression_level=9, metadata=meta)
    return buf.getvalue()


def _nc_write(path: Path, attrs: dict, coords: dict, variables: list) -> None:
    """NetCDF を 1 本書く。中身が同じなら置き換えない（生成時刻は入れない）。

    coords は 次元の名前 → 値の並び。variables は (名前, 型, 次元, 0.1 倍した値の配列, 属性)。"""
    import netCDF4
    import numpy as np

    from export_dist import write_if_changed as replace_if_changed

    tmp = path.with_name(f".{path.name}.tmp")
    with netCDF4.Dataset(tmp, "w", format="NETCDF4") as ds:
        for k, v in attrs.items():
            ds.setncattr(k, v)
        for dim, values in coords.items():
            ds.createDimension(dim, len(values))
            if dim == "station":
                v = ds.createVariable("station_code", "i4", ("station",))
                v.long_name = "JMA station code"
                v[:] = np.array([c for c, _ in values], dtype=np.int32)
                ds.createVariable("station_name", str, ("station",))[:] = np.array(
                    [n for _, n in values], dtype=object)
            else:
                ds.createVariable(dim, "i1", (dim,))[:] = np.array(values, dtype=np.int8)
        for name, typ, dims, data, extra in variables:
            var = ds.createVariable(name, typ, dims, fill_value=NC_FILL[typ], zlib=True,
                                    complevel=5, shuffle=True)
            var.set_auto_maskandscale(False)
            var.scale_factor = 0.1
            for k, v in extra.items():
                var.setncattr(k, v)
            var[:] = data
    replace_if_changed(tmp, path)


def normals_nc(path: Path, stations: list, monthly: list, annual: list, daily: list) -> None:
    """月・年・日の平年値を 1 本に。行は CSV と同じもの（値の無い所は欠測）。"""
    import numpy as np

    at = {code: i for i, (code, _) in enumerate(stations)}
    n = len(stations)
    variables = []
    for k, e in enumerate(ELEMS):
        typ, unit, what = NC_ELEMENTS[e]
        fill = NC_FILL[typ]
        mo = np.full((n, 12), fill, dtype=typ)
        yr = np.full((n,), fill, dtype=typ)
        dy = np.full((n, 12, 31), fill, dtype=typ)
        for r in monthly:
            if r[3 + k] is not None:
                mo[at[r[0]], r[2] - 1] = round(r[3 + k] * 10)
        for r in annual:
            if r[2 + k] is not None:
                yr[at[r[0]]] = round(r[2 + k] * 10)
        for r in daily:
            if r[4 + k] is not None:
                dy[at[r[0]], r[2] - 1, r[3] - 1] = round(r[4 + k] * 10)
        total = "total" if e in ("precip", "sun") else "mean"
        variables += [
            (f"{e}_month", typ, ("station", "month"), mo,
             {"units": unit, "long_name": f"1991-2020 normal of monthly {total}: {what}"}),
            (f"{e}_year", typ, ("station",), yr,
             {"units": unit, "long_name": f"1991-2020 normal of annual {total}: {what}"}),
            (f"{e}_day", typ, ("station", "month", "day"), dy,
             {"units": unit, "long_name": f"1991-2020 daily normal by calendar day: {what}"})]
    _nc_write(path, {
        "title": "Climatological normals 1991-2020 in Japan (monthly, annual, daily)",
        "source": "気象庁の平年値 1991–2020 (https://www.jma.go.jp/)",
        "attribution": datasets.ATTRIBUTION, "license": datasets.LICENSE, "Conventions": "CF-1.10",
        "period": "1991-2020",
        "note": "_month は月の値（降水量と日照は合計）、_year は気象庁が年として出した値（12 か月の合計と"
                "少し違うことがある）、_day は月日ごとの値。存在しない月日と値の無い所は欠測",
    }, {"station": stations, "month": range(1, 13), "day": range(1, 32)}, variables)


def hourly_nc(path: Path, rows: list) -> None:
    """時刻別の気温の平年（当サイトの推定）。hour = 24 は翌日 0 時。"""
    import numpy as np

    stations = list(dict.fromkeys((r[0], r[1]) for r in rows))
    at = {code: i for i, (code, _) in enumerate(stations)}
    data = np.full((len(stations), 12, 31, 24), NC_FILL["i2"], dtype="i2")
    for r in rows:
        for h, v in enumerate(r[4:28]):
            if v is not None:
                data[at[r[0]], r[2] - 1, r[3] - 1, h] = round(v * 10)
    _nc_write(path, {
        "title": "時刻別の気温の平年（当サイトが時別値から計算した推定）",
        "note": "気象庁の平年値ではありません。気象庁の日平均の平年値と時別値をもとに "
                "weather.time-j.net が計算した推定です。hour = 24 は翌日 0 時の値。日本時間",
        "attribution": datasets.CITATION_ESTIMATE, "license": datasets.LICENSE,
        "Conventions": "CF-1.10", "period": "1991-2020",
    }, {"station": stations, "month": range(1, 13), "day": range(1, 32), "hour": range(1, 25)},
        [("temp", "i2", ("station", "month", "day", "hour"), data,
          {"units": "degC", "long_name": "hourly temperature normal (estimated by weather.time-j.net, not JMA)"})])


def write_if_changed(path: Path, data: bytes) -> None:
    if path.is_file() and path.read_bytes() == data:
        return
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def export(master: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    sig = signature(master)
    monthly, annual, daily, hourly = [], [], [], []
    names: dict[int, str] = {}
    for nml in _load(master, "normals"):
        code, name = nml["code"], nml.get("name") or str(nml["code"])
        names[code] = name
        monthly += monthly_rows(code, name, nml)
        row = annual_row(code, name, nml)
        if row:
            annual.append(row)
        daily += daily_rows(code, name, nml)

    plans = {"all_days": 0, "sample_days": 0}
    for obj in _load(master, "normals_hourly"):
        code = obj["code"]
        rows = hourly_rows(code, names.get(code) or obj.get("name") or str(code), obj)
        if not rows:
            continue
        hourly += rows
        plan = (obj.get("sample") or {}).get("plan")
        plans["all_days" if plan in ("obs-all-days", "full") else "sample_days"] += 1

    files = {"monthly.csv": csv_bytes(datasets.NORMALS_MONTHLY_COLUMNS, monthly),
             "daily.csv.gz": gzip.compress(csv_bytes(datasets.NORMALS_DAILY_COLUMNS, daily),
                                           compresslevel=6, mtime=0)}
    if annual:                  # 年の値を持たない元データ（手元の見本）では、見出しだけのファイルを出さない
        files["annual.csv"] = csv_bytes(datasets.NORMALS_ANNUAL_COLUMNS, annual)
    meta = {"attribution": datasets.ATTRIBUTION, "license": datasets.LICENSE,
            "source": "気象庁の平年値 1991–2020"}
    polars = have_polars()
    if polars:
        files["daily.parquet"] = parquet_bytes(datasets.NORMALS_DAILY_COLUMNS, daily, meta)
        if hourly:
            files["hourly.parquet"] = parquet_bytes(datasets.NORMALS_HOURLY_COLUMNS, hourly, {
                "title": "時刻別の気温の平年（当サイトが時別値から計算した推定）",
                "note": "気象庁の平年値ではありません。気象庁の日平均の平年値と時別値をもとに "
                        "weather.time-j.net が計算した推定です。h24 は翌日 0 時の値。単位は℃。",
                "attribution": datasets.CITATION_ESTIMATE, "license": datasets.LICENSE})
    for fname in ("annual.csv", "daily.parquet", "hourly.parquet"):
        if fname not in files:
            (out / fname).unlink(missing_ok=True)
    for fname, data in files.items():
        write_if_changed(out / fname, data)

    normals_nc(out / "normals.nc", sorted(names.items()), monthly, annual, daily)
    if hourly:
        hourly_nc(out / "hourly.nc", hourly)
    else:
        (out / "hourly.nc").unlink(missing_ok=True)

    def count(rows, idx) -> int:
        return len({r[0] for r in rows if r[idx] is not None})

    info = {
        "period": "1991-2020",
        "stations": len(names),
        # 要素ごとの地点数（値が 1 つでもある地点）
        "elements": {e: count(monthly, 3 + i) for i, e in enumerate(ELEMS)},
        "rows": {"monthly": len(monthly), "annual": len(annual), "daily": len(daily)},
        "feb29_rows": sum(1 for r in daily if (r[2], r[3]) == (2, 29)),
        "hourly_stations": len({r[0] for r in hourly}),
        "hourly_plans": plans,
        # 頁と .md に見本として出す 1 行（東京があれば東京）
        "hourly_sample": next((r for r in hourly if r[0] == 47662), hourly[0] if hourly else None),
    }
    write_if_changed(out / META_NAME, json.dumps(info, ensure_ascii=False, sort_keys=True,
                                                 indent=1).encode("utf-8"))
    write_if_changed(out / STATE_NAME, json.dumps(
        {"signature": sig, "parquet": polars, "netcdf": NC_FORMAT}).encode("utf-8"))
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="平年値を配布用の表にする")
    ap.add_argument("--master", default="master")
    ap.add_argument("--out", default="dist/normals")
    args = ap.parse_args(argv)
    info = export(BASE / args.master, BASE / args.out)
    print(f"[normals] 平年値 {info['stations']} 地点・時刻別 {info['hourly_stations']} 地点を書き出しました"
          + ("" if have_polars() else "（polars が無いので Parquet は作りません）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
