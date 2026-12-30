#!/usr/bin/env python3
"""手元の時別値から、R2 に置く NetCDF と Excel を作る。入力は export_hourly.py（CSV）と同じ。

    dist/hourly/
      months/{yyyy-mm}.nc     全地点 × 1 か月（プログラム・AI 向け。全国を比べる）
      stations/{code}.nc      1 地点 × 全期間（プログラム・AI 向け。1 地点を長く見る）
      stations/{code}.xlsx    1 地点 × 全期間（人向け。1 年 1 シート）
      files.json              どのファイルがあるか（大きさ・期間・項目ごとの地点の数）

時刻は日本時間で、その時刻「まで」の値。月のファイルは 1 日 01:00 から翌月 1 日 00:00 まで
（年の CSV と同じ区切り）。読み方は export_hourly.py の関数を使うので、npz より obsdl を
優先する順も同じ。どこにも通信しない。

次のようにする。
- 地点ごとに並べて読み、地点のファイルを書く。読んだ配列は dist/.hourly.files.cache/ に控え、
  月のファイルはそこから年ごとに並べて作る（全地点ぶんを一度にメモリへ載せない）。
- 入力の変わっていない地点は読まない。中身の変わっていない年の月は作らない。控えは
  dist/.hourly.files.state.json（控えは 2 つとも R2 へ上げるフォルダーの外）。消せば全部作り直す。
- 同じ中身からは同じバイト列（作った時刻を入れない）。中身が同じファイルは置き換えない。
- 一時ファイルは名前を "." で始める。途中で止めても、次は続きから。
- export_hourly.py と同じロックを使い、二重に動かない。

officework（0.23.0 以上）と polars が無ければ、Excel は作らない。

使い方:
    python export_hourly_files.py [--data data] [--out dist/hourly] [--years 1991-2020] [--jobs N]
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import netCDF4
import numpy as np

import export_excel
from export_dist import ATTRIBUTION, LICENSE, write_if_changed
from export_hourly import (DIRECTIONS, ELEMENTS, FILL, IDS, TEXT, find_inputs, lock_out,
                           read_station, station_list, write_atomic)
from export_hourly import write_if_changed as write_bytes_if_changed

BASE = Path(__file__).resolve().parent
FORMAT = 1                  # ファイルの作りを変えたら上げる（全部作り直す）
SAVE_EVERY = 5.0            # 控えを書く間隔（秒）
FLAG_FILL = np.int8(-1)     # 品質と均質番号の欠測（日別の .nc と同じ）
XLSX_LIMIT = 5 * 1000 * 1000        # これを超える本が出たら、分け方を考え直す

# 項目 → (NetCDF の units, long_name, Excel のシート名)。値は ×10 の整数（風向だけは番号）
NC_VARS = {
    "temp": ("degC", "air temperature at the time", "気温"),
    "precip": ("mm", "precipitation in the preceding hour", "降水量"),
    "sun": ("h", "sunshine duration in the preceding hour", "日照時間"),
    "wind_speed": ("m/s", "wind speed (10-minute mean up to the time)", "風速"),
    "wind_dir": ("", "wind direction (16 points; flag_meanings are Japanese names)", "風向"),
    "humidity": ("%", "relative humidity", "湿度"),
    "pressure": ("hPa", "station pressure", "現地気圧"),
}
TIME_COMMENT = ("Japan Standard Time (UTC+09:00). Each value is for the time or for the hour ending at it. "
                "時刻は日本時間で、その時刻「まで」の値。24 時は翌日の 00:00。"
                "xarray などは time を UTC に直して読むので、日本時間で選ぶときは time_jst を使う。"
                "気象庁の 1 日は 1 時から 24 時なので、日ごとにまとめるときは time_jst から 1 時間を引いた日付を使う。")
TIME_JST_NAME = ("local time in Japan (JST, UTC+09:00), written without an offset; "
                 "each value is up to (ending at) this time")
NOTE = ("値は気象庁の時別値。品質情報（_q）は 8 = 正常値、5 = 準正常値、4 = 資料不足値、2 = 疑問値、"
        "1 = 欠測。4 以下の値は統計に入れないこと。欠測は 0 ではない。"
        "temp_homog は気温の均質番号（番号が違う期間は単純に比べられない）")


def log(msg: str) -> None:
    print(f"[hourly-files] {msg}", flush=True)


def hour_of(y: int, m: int = 1) -> int:
    """その年の配列（1 月 1 日 01:00 が 0）で、m 月 1 日 01:00 の位置。m = 13 は年の終わり。"""
    if m > 12:
        return (366 if calendar.isleap(y) else 365) * 24
    return (date(y, m, 1) - date(y, 1, 1)).days * 24


def stamp_of(start_year: int, hour: int) -> str:
    """start_year の 1 月 1 日 01:00 から hour 時間後の日本時間。"""
    t = np.datetime64(f"{start_year}-01-01T01", "h") + int(hour)
    return f"{np.datetime_as_string(t)}:00"


def tidy(arrays: dict) -> dict:
    """読んだままの配列を、書く形にする。CSV と同じく、0 以下の番号は「無い」。
    均質番号は気温の値がある時刻だけ。"""
    out = {}
    for eid, (v, q, h) in arrays.items():
        got = {"v": v, "q": np.where(q > 0, q, FLAG_FILL)}
        if eid == "temp":
            got["h"] = np.where((v != FILL) & (h > 0), h, FLAG_FILL)
        for k in ("q", "h"):
            if k in got:
                if got[k].max(initial=-1) > 127:
                    raise ValueError(f"{eid} の番号が int8 に収まりません")
                got[k] = got[k].astype(np.int8)
        out[eid] = got
    return out


# ---------------------------------------------------------------- NetCDF

def write_netcdf(path: Path, title: str, stations: list[dict], units_from: str, minutes: np.ndarray,
                 data: dict, chunk: tuple[int, int]) -> None:
    """(station, time) の 1 本。data は {項目: {"v"/"q"/"h": 2 次元の配列}}。中身が同じなら置き換えない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with netCDF4.Dataset(tmp, "w", format="NETCDF4") as ds:
        ds.title = title
        ds.source = "気象庁ホームページ (https://www.jma.go.jp/)"
        ds.attribution = ATTRIBUTION
        ds.license = LICENSE
        ds.Conventions = "CF-1.10"
        ds.timezone = "Asia/Tokyo (JST, UTC+09:00)"
        first, last = (np.datetime64(units_from, "m") + int(minutes[i]) for i in (0, -1))
        ds.time_coverage = f"{first}+09:00..{last}+09:00"
        ds.note = NOTE
        ds.createDimension("station", len(stations))
        ds.createDimension("time", len(minutes))
        v = ds.createVariable("station_code", "i4", ("station",))
        v.long_name = "JMA station code (kansho: WMO-style 5 digits / AMeDAS: etrn 4 digits)"
        v[:] = np.array([s["code"] for s in stations], dtype=np.int32)
        ds.createVariable("station_name", str, ("station",))[:] = np.array(
            [s["name"] for s in stations], dtype=object)
        for key, unit in (("lat", "degrees_north"), ("lon", "degrees_east"), ("alt", "m")):
            v = ds.createVariable(key, "f4", ("station",), fill_value=np.float32(np.nan))
            v.units = unit
            v[:] = np.array([np.nan if s[key] is None else float(s[key]) for s in stations], np.float32)
        def put_time(name: str, units: str, long_name: str):
            # 全期間の本では時刻だけで 1MB になるので、時刻も圧縮する
            v = ds.createVariable(name, "i4", ("time",), zlib=True, complevel=5, shuffle=True,
                                  chunksizes=(chunk[1],))
            v.units = units
            v.long_name = long_name
            v[:] = minutes
            return v

        # time は毎正時の amedas/hourly/ と同じ持ち方。time_jst は同じ時刻を時差を付けずに書いた補助の座標
        put_time("time", f"minutes since {units_from}:00+09:00", "time (end of the hour)").comment = TIME_COMMENT
        put_time("time_jst", f"minutes since {units_from.replace('T', ' ')}:00", TIME_JST_NAME)

        def put(name: str, typ: str, fill, values: np.ndarray):
            var = ds.createVariable(name, typ, ("station", "time"), fill_value=fill,
                                    zlib=True, complevel=5, shuffle=True, chunksizes=chunk)
            var.set_auto_maskandscale(False)        # 整数のまま素通しで置く
            var.coordinates = "time_jst"
            var[:, :] = values
            return var

        for eid in IDS:
            if eid not in data:
                continue
            unit, long_name, _ = NC_VARS[eid]
            var = put(eid, "i2", np.int16(FILL), data[eid]["v"])
            var.long_name = long_name
            if eid == TEXT:
                var.flag_values = np.arange(len(DIRECTIONS), dtype=np.int16)
                var.flag_meanings = " ".join(DIRECTIONS)
            else:
                var.units = unit
                var.scale_factor = 0.1
            var = put(f"{eid}_q", "i1", FLAG_FILL, data[eid]["q"])
            var.long_name = f"JMA quality information for {eid} (8 = normal)"
            if eid == "temp":
                var = put("temp_homog", "i1", FLAG_FILL, data[eid]["h"])
                var.long_name = "JMA homogeneity number for temp (changes with relocation or new instruments)"
    write_if_changed(tmp, path)


# ---------------------------------------------------------------- Excel

def write_excel(path: Path, station: dict, y_first: int, years: dict[int, dict], first: str, last: str) -> None:
    """1 地点の本。years は {年: {項目: {"v", "q"}}}。項目ごと・新しい年から 1 年 1 シート。"""
    tables = []
    used = []
    hours = [f"{h}時" for h in range(1, 25)]
    for eid in IDS:
        sheet_name = NC_VARS[eid][2]
        for y in sorted(years, reverse=True):
            got = years[y].get(eid)
            if got is None or not (got["v"] != FILL).any():
                continue
            if eid not in used:
                used.append(eid)
            days = len(got["v"]) // 24
            v = got["v"].reshape(days, 24)
            q = got["q"].reshape(days, 24)
            dates = [date.fromordinal(date(y, 1, 1).toordinal() + i) for i in range(days)]
            columns = {"月": ("Int32", [d.month for d in dates]), "日": ("Int32", [d.day for d in dates])}
            for h, label in enumerate(hours):
                if eid == TEXT:
                    columns[label] = ("String", [None if x == FILL else DIRECTIONS[x] for x in v[:, h].tolist()])
                else:
                    columns[label] = ("Float64", [None if x == FILL else x / 10 for x in v[:, h].tolist()])
            bad = (v != FILL) & (q > 0) & (q <= export_excel.datasets.QUALITY_EXCLUDE_MAX)
            tables.append(export_excel.table(
                f"{sheet_name} {y}", columns, freeze=2, widths=[5, 5, *[6] * 24],
                one=() if eid == TEXT else range(2, 26),
                low=[(int(r), int(c) + 2) for r, c in zip(*np.nonzero(bad))]))
    name, code = station["name"], station["code"]
    meanings = "、".join(f"{NC_VARS[i][2]}{f'（{u}）' if u else ''}: {m}" for i, _, u, m in ELEMENTS if i in used)
    about = [f"{name}（地点番号 {code}）の 1 時間ごとの観測値",
             f"入っている期間: {first.replace('T', ' ')} から {last.replace('T', ' ')} まで（日本時間）",
             "シートは項目と年ごとです。1 行が 1 日、列は「1時」から「24時」です。",
             "時刻は日本時間で、その時刻「まで」の値です。「24時」は翌日の 0 時です。",
             "降水量と日照時間は、その時刻の前 1 時間の合計です。",
             meanings,
             "観測所の移転や測器の交換で、前後の値をそのまま比べられないことがあります。",
             export_excel.ABOUT_QUALITY, *export_excel.ABOUT_COMMON]
    export_excel.write_book(path, about, tables)


# ---------------------------------------------------------------- 地点（子プロセス）

def build_station(station: dict, paths: list[Path], out: Path, cache: Path,
                  span: tuple[int, int] | None, excel: bool) -> dict:
    """1 地点を読んで、控えと地点のファイルを書く。戻り値は控え（state）に残す内容。"""
    code = station["code"]
    y0, y1, arrays, unknown = read_station(paths)
    arrays = tidy(arrays)
    years: dict[int, dict] = {}
    for y in range(y0, y1 + 1):
        if span and not span[0] <= y <= span[1]:
            continue
        lo = (date(y, 1, 1) - date(y0, 1, 1)).days * 24
        part = {eid: {k: a[lo:lo + hour_of(y, 13)] for k, a in arrays[eid].items()} for eid in IDS if eid in arrays}
        part = {eid: g for eid, g in part.items() if (g["v"] != FILL).any() or (g["q"] != FLAG_FILL).any()}
        if part:
            years[y] = part

    # 地点の期間は、値のある最初の年から最後の年まで。その外の品質情報だけの年（観測が始まる前の
    # 「欠測」など）は、地点のファイルにも月のファイルにも入れない（CSV も年のファイルを作らない）
    valued = [y for y, part in years.items() if any((g["v"] != FILL).any() for g in part.values())]
    years = {y: part for y, part in years.items() if valued and valued[0] <= y <= valued[-1]}
    hashes, have = {}, {}
    for y, part in years.items():
        h = hashlib.sha256()
        for eid, got in part.items():
            h.update(eid.encode())
            for k in sorted(got):
                h.update(got[k].tobytes())
        hashes[str(y)] = h.hexdigest()
        have[str(y)] = [eid for eid, g in part.items() if (g["v"] != FILL).any()]

    cache.mkdir(parents=True, exist_ok=True)
    tmp = cache / f".{code}.tmp.npz"
    np.savez_compressed(tmp, **{f"{y}.{eid}.{k}": a for y, part in years.items()
                                for eid, got in part.items() for k, a in got.items()})
    tmp.replace(cache / f"{code}.npz")

    nc_path, xlsx_path = out / "stations" / f"{code}.nc", out / "stations" / f"{code}.xlsx"
    entry = {"years": hashes, "have": have, "unknown": sorted(unknown), "nc": None, "xlsx": None}
    if not valued:
        nc_path.unlink(missing_ok=True)
        xlsx_path.unlink(missing_ok=True)
        return entry

    # 間の空いた年も欠測として持つ
    a, z = valued[0], valued[-1]
    elements = [eid for eid in IDS if any(eid in have[str(y)] for y in valued)]
    total = (date(z + 1, 1, 1) - date(a, 1, 1)).days * 24
    data = {}
    for eid in elements:
        data[eid] = {k: np.full((1, total), FILL if k == "v" else FLAG_FILL, np.int16 if k == "v" else np.int8)
                     for k in (("v", "q", "h") if eid == "temp" else ("v", "q"))}
    present = np.zeros(total, dtype=bool)
    for y in range(a, z + 1):
        lo = (date(y, 1, 1) - date(a, 1, 1)).days * 24
        for eid in elements:
            got = years.get(y, {}).get(eid)
            if got:
                for k, arr in got.items():
                    data[eid][k][0, lo:lo + len(arr)] = arr
                present[lo:lo + len(got["v"])] |= got["v"] != FILL
    idx = np.nonzero(present)[0]
    entry["first"], entry["last"] = stamp_of(a, idx[0]), stamp_of(a, idx[-1])
    write_netcdf(nc_path, f"Hourly surface observations at {station['name']} ({code})", [station],
                 f"{a}-01-01T00:00", np.arange(1, total + 1, dtype=np.int32) * 60, data,
                 (1, min(8784, total)))
    entry["nc"] = nc_path.stat().st_size
    if excel:
        write_excel(xlsx_path, station, a, {y: years[y] for y in valued}, entry["first"], entry["last"])
        entry["xlsx"] = xlsx_path.stat().st_size
    return entry


# ---------------------------------------------------------------- 月（子プロセス）

def build_year(y: int, stations: list[dict], with_year: set[int], elements: list[str],
               out: Path, cache: Path) -> dict:
    """1 年ぶんの月のファイルを書く。戻り値は {yyyy-mm: {bytes, elements}}。"""
    total = hour_of(y, 13)
    data = {}
    for eid in elements:
        data[eid] = {k: np.full((len(stations), total), FILL if k == "v" else FLAG_FILL,
                                np.int16 if k == "v" else np.int8)
                     for k in (("v", "q", "h") if eid == "temp" else ("v", "q"))}
    for i, s in enumerate(stations):
        if s["code"] not in with_year:
            continue
        with np.load(cache / f"{s['code']}.npz") as z:
            for eid in elements:
                for k, arr in data[eid].items():
                    key = f"{y}.{eid}.{k}"
                    if key in z.files:
                        arr[i] = z[key]

    index = {}
    for m in range(1, 13):
        lo, hi = hour_of(y, m), hour_of(y, m + 1)
        counts = {eid: int((data[eid]["v"][:, lo:hi] != FILL).any(axis=1).sum()) for eid in elements}
        ym = f"{y}-{m:02d}"
        path = out / "months" / f"{ym}.nc"
        if not any(counts.values()):
            path.unlink(missing_ok=True)
            continue
        month = {eid: {k: a[:, lo:hi] for k, a in got.items()} for eid, got in data.items()}
        write_netcdf(path, f"Hourly surface observations in Japan {ym}", stations, f"{y}-{m:02d}-01T00:00",
                     np.arange(1, hi - lo + 1, dtype=np.int32) * 60, month, (len(stations), hi - lo))
        index[ym] = {"bytes": path.stat().st_size, "elements": {e: n for e, n in counts.items() if n}}
    return index


# ---------------------------------------------------------------- まとめ

def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("format") == FORMAT:
            return state
    except (OSError, ValueError):
        pass
    return {"format": FORMAT, "stations": {}, "years": {}}


def export(data_dir: Path, out: Path, listed: list[dict], jobs: int,
           span: tuple[int, int] | None = None) -> int:
    """作る。戻り値は、失敗した地点と年の数。"""
    started = time.monotonic()
    inputs = find_inputs(data_dir)
    if not inputs:
        log(f"時別の入力がありません（{data_dir}）。何も変えません")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    lock = lock_out(out)
    if lock is None:
        log("export_hourly か export_hourly_files が動いています。二重には動かしません")
        return 1
    for folder in (out, out / "months", out / "stations"):      # 前に途中で止められた残り
        for pattern in (".*.tmp", ".*.tmp.xlsx"):
            for tmp in folder.glob(pattern):
                tmp.unlink()
    cache = out.with_name(f".{out.name}.files.cache")
    state_path = out.with_name(f".{out.name}.files.state.json")
    state = load_state(state_path)
    excel = export_excel.available()
    if not excel:
        log("officework（0.23.0 以上）か polars が無いので Excel は作りません")

    def save() -> None:
        write_atomic(state_path, json.dumps(state, sort_keys=True).encode("utf-8"))

    meta = {int(s["code"]): {"code": int(s["code"]), "name": s["name"],
                             **{k: s.get(k) for k in ("lat", "lon", "alt")}} for s in listed}
    old = state["stations"]
    failed = 0
    todo, keep = [], set()
    for code in sorted(inputs):
        if code not in meta:
            log(f"  地点 {code} が stations.json にありません。飛ばします")
            failed += 1
            if str(code) in old:          # 前に作ったものは残す
                keep.add(str(code))
            continue
        keep.add(str(code))
        sig = [list(span) if span else None, meta[code],
               *([p.relative_to(data_dir).as_posix(), p.stat().st_size, p.stat().st_mtime_ns] for p in inputs[code])]
        prev = old.get(str(code))
        intact = (prev and prev["sig"] == sig and (cache / f"{code}.npz").is_file()
                  and (prev["nc"] is None or (out / "stations" / f"{code}.nc").is_file())
                  and (not excel or prev["nc"] is None or (out / "stations" / f"{code}.xlsx").is_file()))
        if not intact:
            todo.append((code, sig))
    for gone in set(old) - keep:                 # 入力から無くなった地点
        (cache / f"{gone}.npz").unlink(missing_ok=True)
        del old[gone]
    log(f"地点 {len(keep):,}（読み直す {len(todo):,}）、{jobs} 並列")

    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(build_station, meta[code], inputs[code], out, cache, span, excel): (code, sig)
                   for code, sig in todo}
        saved = reported = time.monotonic()
        for n, f in enumerate(as_completed(futures), 1):
            code, sig = futures[f]
            try:
                entry = f.result()
            except Exception as e:            # 1 地点の壊れた入力で、ほかの地点を止めない（前の物は残す）
                log(f"  失敗 {code}: {e}")
                failed += 1
                continue
            old[str(code)] = {**entry, "sig": sig}
            now = time.monotonic()
            if now - reported >= 5 or n == len(todo):
                log(f"  {n:,}/{len(todo):,} 地点（{now - started:.0f} 秒）")
                reported = now
            if now - saved >= SAVE_EVERY:
                save()
                saved = now
        save()

        # 月。地点の並びは、どのファイルでも同じ（入力のある全地点、番号順）
        codes = sorted(int(c) for c in old)
        stations = [meta.get(c) or old[str(c)]["sig"][1] for c in codes]
        elements = [e for e in IDS if any(e in have for s in old.values() for have in s["have"].values())]
        years = sorted({int(y) for s in old.values() for y, have in s["have"].items() if have})
        done = state["years"]
        for gone in set(done) - {str(y) for y in years}:
            del done[gone]
        jobs_year = {}
        for y in years:
            hashes = [old[str(c)]["years"].get(str(y)) for c in codes]
            key = hashlib.sha256(json.dumps([stations, elements, hashes], ensure_ascii=False,
                                            sort_keys=True).encode()).hexdigest()
            prev = done.get(str(y))
            if prev and prev["key"] == key and all((out / "months" / f"{ym}.nc").is_file() for ym in prev["months"]):
                continue
            with_year = {c for c, h in zip(codes, hashes) if h}
            jobs_year[pool.submit(build_year, y, stations, with_year, elements, out, cache)] = (y, key)
        log(f"年 {len(years)}（月を作り直す {len(jobs_year)}）")
        for n, f in enumerate(as_completed(jobs_year), 1):
            y, key = jobs_year[f]
            try:
                months = f.result()
            except Exception as e:
                log(f"  失敗 {y} 年の月: {e}")
                failed += 1
                continue
            done[str(y)] = {"key": key, "months": months}
            save()
            now = time.monotonic()
            if now - reported >= 5 or n == len(jobs_year):
                log(f"  {n}/{len(jobs_year)} 年（{now - started:.0f} 秒）")
                reported = now
    save()

    # 控えの掃除（地点が残らなければフォルダーごと）
    if cache.is_dir() and not old:
        shutil.rmtree(cache)
    months = {ym: v for y in state["years"].values() for ym, v in y["months"].items()}
    listing = {}
    for c, s in old.items():
        if s["nc"] is None:
            continue
        entry = {"nc": s["nc"], "first": s["first"], "last": s["last"]}
        xlsx = out / "stations" / f"{c}.xlsx"
        if xlsx.is_file():
            entry["xlsx"] = xlsx.stat().st_size
        listing[c] = entry
    # 一覧に無いファイルは消す（入力から無くなった物、--years の外になった物）。失敗があれば残しておく
    if not failed:
        for folder, pattern, known in (("months", "*.nc", months), ("stations", "*.nc", listing),
                                       ("stations", "*.xlsx", listing)):
            for p in (out / folder).glob(pattern):
                if not p.name.startswith(".") and p.stem not in known:
                    p.unlink()
    index = {"attribution": ATTRIBUTION, "license": LICENSE, "months": months, "stations": listing}
    write_bytes_if_changed(out / "files.json",
                           json.dumps(index, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":")).encode("utf-8"))
    unknown = {u for s in old.values() for u in s["unknown"]}
    if unknown:
        log(f"知らない項目は出していません: {'、'.join(sorted(unknown))}（ELEMENTS に足してください）")
    big = [c for c, e in listing.items() if e.get("xlsx", 0) > XLSX_LIMIT]
    if big:
        log(f"5MB を超える Excel が {len(big)} 冊あります。分け方を考え直してください")
    log(f"終了: 月 {len(months):,} 本・地点 {len(listing):,}・失敗 {failed}（{time.monotonic() - started:.0f} 秒）")
    return failed


def parse_years(text: str) -> tuple[int, int]:
    a, _, z = text.partition("-")
    span = int(a), int(z or a)
    if span[0] > span[1]:
        raise argparse.ArgumentTypeError("年の範囲が逆です")
    return span


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="時別値から、R2 に置く NetCDF と Excel を作る")
    ap.add_argument("--data", type=Path, default=BASE / "data")
    ap.add_argument("--out", type=Path, default=BASE / "dist" / "hourly")
    ap.add_argument("--stations", type=Path, help="stations.json（既定は data/obsdl/ の控え、無ければ取る）")
    ap.add_argument("--years", type=parse_years, help="出す年の範囲（例 1991-2020）。省くと入力の全部")
    ap.add_argument("--jobs", type=int, default=min(12, os.cpu_count() or 1))
    args = ap.parse_args(argv)
    data, out = args.data.resolve(), args.out.resolve()
    # 通信しないので、地点の一覧の控えが無ければ止める
    if not args.stations and not (data / "obsdl" / "_stations.json").is_file():
        log(f"地点の一覧がありません（{data / 'obsdl' / '_stations.json'}）。--stations で指定してください")
        return 1
    return 1 if export(data, out, station_list(data, args.stations), max(1, args.jobs), args.years) else 0


if __name__ == "__main__":
    sys.exit(main())
