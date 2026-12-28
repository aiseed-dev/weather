#!/usr/bin/env python3
"""配布用の年ごとの NetCDF（dist/daily/years/）を、月ごとに切り出す。

    dist/daily/months/
      {yyyy-mm}.nc     全地点 × 1 か月
      index.json       どの月があるか（大きさ・項目ごとの値のある地点の数）と、年ごとの地点の数

変数・次元（station, time）・型・単位・欠測・属性・圧縮は年ごとのファイルと同じで、
地点も年ごとと同じ全地点（値の無い地点は欠測）。月をつなげると年のファイルになる。
違うのは題（title）と期間（time_coverage）だけ。値が 1 つも無い月は作らない。

決まりは export_tables.py と同じ: generate.py が別のプロセスで呼び、元の年の .nc が
変わった年だけ読み、中身が同じ月は置き換えない。持ち時間（--budget 秒）を超えたら
そこで終え、残りは次の回に作る。一時ファイルは名前を "." で始める。

配布の .nc は次元の大きさが固定（unlimited ではない）なので、全体の読みは正しい
（libnetcdf の実寸越え読みの不具合は ncstore.normalize_extents 参照）。

使い方:
    python export_months.py [--out dist/daily] [--budget 40]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE_NAME = ".months.json"
FORMAT = 1                              # 書き方を変えたら上げる（月のファイルだけ作り直す）
EPOCH = date(1870, 1, 1)                # NetCDF の time の起点（export_dist.py）
VALUES = ("tmax", "tmin", "tavg", "precip", "sun")      # 「値がある」を決める変数


def log(msg: str) -> None:
    print(f"[months] {msg}", flush=True)


def load_state(out: Path) -> dict:
    try:
        state = json.loads((out / STATE_NAME).read_text(encoding="utf-8"))
        if state.get("format") == FORMAT:
            return state
    except (OSError, ValueError):
        pass
    return {"format": FORMAT, "years": {}, "done_for": None}


def pending(out: Path) -> bool:
    """作る物が残っていそうなら True。export_tables.py と同じく manifest の更新時刻を見る。"""
    try:
        stamp = (out / "manifest.json").stat().st_mtime_ns
    except OSError:
        return False
    return load_state(out).get("done_for") != stamp or not (out / "months" / "index.json").is_file()


def write_text_if_changed(path: Path, text: str) -> None:
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def save(out: Path, state: dict) -> None:
    months, years = {}, {}
    for src, y in state["years"].items():
        months.update(y["months"])
        if y["months"]:
            years[Path(src).stem] = {"elements": y["elements"]}
    (out / "months").mkdir(parents=True, exist_ok=True)
    write_text_if_changed(out / "months" / "index.json",
                          json.dumps({"months": months, "years": years}, ensure_ascii=False,
                                     sort_keys=True, separators=(",", ":")))
    write_text_if_changed(out / STATE_NAME, json.dumps(state, sort_keys=True))


def split_year(src_path: Path, months_dir: Path) -> tuple[dict, dict, int]:
    """1 年の .nc を 1 回読んで月ごとに書く。戻り値は（月の索引, 年の地点の数, 置き換えた本数）。"""
    import netCDF4
    import numpy as np

    from export_dist import write_if_changed

    with netCDF4.Dataset(src_path) as src:
        src.set_auto_maskandscale(False)
        attrs = {k: src.getncattr(k) for k in src.ncattrs()}
        n_st = len(src.dimensions["station"])
        variables = {}
        for name, v in src.variables.items():
            variables[name] = {"dtype": v.dtype, "dims": v.dimensions, "data": v[:],
                               "attrs": {k: v.getncattr(k) for k in v.ncattrs()},
                               "filters": v.filters() or {}, "chunking": v.chunking()}

    days = [EPOCH + timedelta(days=int(t)) for t in variables["time"]["data"]]
    have = {name: variables[name]["data"] != variables[name]["attrs"]["_FillValue"] for name in VALUES}

    def counts(sel) -> dict:
        return {name: int(have[name][:, sel].any(axis=1).sum()) for name in VALUES}

    months_dir.mkdir(parents=True, exist_ok=True)
    index, n_new = {}, 0
    for month in range(1, 13):
        sel = np.array([i for i, d in enumerate(days) if d.month == month], dtype=int)
        if not len(sel):
            continue
        c = counts(sel)
        if not any(c.values()):
            continue
        ym = f"{days[sel[0]].year}-{month:02d}"
        a, b = int(sel[0]), int(sel[-1]) + 1
        path = months_dir / f"{ym}.nc"
        tmp = months_dir / f".{ym}.nc.tmp"
        with netCDF4.Dataset(tmp, "w", format="NETCDF4") as ds:
            for k, value in attrs.items():
                if k == "title":
                    value = f"Daily surface observations in Japan {ym}"
                elif k == "time_coverage":
                    value = f"{days[a].isoformat()}..{days[b - 1].isoformat()}"
                ds.setncattr(k, value)
            ds.createDimension("station", n_st)
            ds.createDimension("time", b - a)
            for name, v in variables.items():
                kw = {}
                if v["chunking"] != "contiguous":
                    size = {"station": n_st, "time": b - a}
                    kw["chunksizes"] = tuple(min(n, size[d]) for n, d in zip(v["chunking"], v["dims"]))
                if v["filters"].get("zlib"):
                    kw.update(zlib=True, complevel=v["filters"]["complevel"], shuffle=v["filters"]["shuffle"])
                if "_FillValue" in v["attrs"]:
                    kw["fill_value"] = v["attrs"]["_FillValue"]
                var = ds.createVariable(name, v["dtype"], v["dims"], **kw)
                var.set_auto_maskandscale(False)        # 整数のまま素通しで置く
                for k, value in v["attrs"].items():
                    if k != "_FillValue":
                        var.setncattr(k, value)
                var[:] = v["data"][tuple(slice(a, b) if d == "time" else slice(None) for d in v["dims"])]
        n_new += write_if_changed(tmp, path)
        index[ym] = {"bytes": path.stat().st_size, "elements": c}
    return index, counts(slice(None)), n_new


def export(out: Path, budget: float) -> int:
    """作れるだけ作る。戻り値は残った年の数。"""
    started = time.monotonic()
    manifest = out / "manifest.json"
    stamp = manifest.stat().st_mtime_ns
    man = json.loads(manifest.read_text(encoding="utf-8"))
    sources = [y["path"] for y in sorted(man["years"], key=lambda e: -e["year"])]

    state = load_state(out)
    state["done_for"] = None
    done = state["years"]
    months_dir = out / "months"
    for p in set(done) - set(sources):              # 元の年が無くなった月は消す
        for ym in done.pop(p)["months"]:
            (months_dir / f"{ym}.nc").unlink(missing_ok=True)

    sources.sort(key=lambda p: p in done)           # まだ 1 度も作っていない年から
    n_new, remaining = 0, 0
    for src_path in sources:
        src = out / src_path
        if not src.is_file():
            continue
        st = src.stat()
        key = [st.st_size, st.st_mtime_ns]
        prev = done.get(src_path)
        intact = prev and all((months_dir / f"{ym}.nc").is_file() for ym in prev["months"])
        if intact and prev["src_stat"] == key:
            continue
        if time.monotonic() - started >= budget:
            remaining += 1
            continue
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if intact and prev["src_sha256"] == sha:
            prev["src_stat"] = key
            continue
        months, elements, n = split_year(src, months_dir)
        n_new += n
        for ym in set(prev["months"] if prev else ()) - set(months):
            (months_dir / f"{ym}.nc").unlink(missing_ok=True)
        done[src_path] = {"src_stat": key, "src_sha256": sha, "months": months, "elements": elements}
        save(out, state)                            # 途中で止められても、次の回は続きから

    if not remaining:
        state["done_for"] = stamp
    save(out, state)
    log(f"書いた月 {n_new} 本・残り {remaining} 年（{time.monotonic() - started:.0f} 秒）"
        + ("。残りは次の回に作ります" if remaining else ""))
    return remaining


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="年ごとの NetCDF を月ごとに切り出す")
    ap.add_argument("--out", default="dist/daily")
    ap.add_argument("--budget", type=float, default=40.0,
                    help="この秒数を超えたら新しい年に取りかからない")
    args = ap.parse_args(argv)
    export(BASE / args.out, args.budget)
    return 0


if __name__ == "__main__":
    sys.exit(main())
