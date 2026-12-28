#!/usr/bin/env python3
"""配布用の NetCDF（dist/daily/）から、表のファイル（Parquet・CSV）を作る。

    dist/daily/
      years/{yyyy}.parquet     全地点 × 1 年（1 行 = 1 地点 1 日）
      stations/{code}.csv.gz   1 地点 × 全期間
      stations.csv             地点の一覧

NetCDF はそのまま残し、pandas・DuckDB・Excel などの人がすぐ読める形を足す。
観測ストアではなく export_dist.py が書いた NetCDF から作るのは、値の決まり
（どれが欠測か、どの地点を含めるか）を 1 か所に保つため。

generate.py が 10 分ごとの公開の途中で別のプロセスとして呼ぶので、次のようにする。

- **持ち時間（--budget 秒）を超えたら、そこで終える。** 残りは次の回に作る。
  全部を一度に作ると数分かかり、そのあいだ公開が止まるため。
- 元の .nc が変わったものだけ作り直す。.nc の大きさと更新時刻が同じなら中身も
  読まない（1,500 本を毎回ハッシュしない）。違うときは sha256 で比べる。
- 控え（.tables.json）と manifest.json は、まとまりごとに書く。途中で止められても
  次の回は続きから。
- 同じ中身なら同じバイト列にする（gzip の mtime は 0、生成時刻は入れない）。
  Pages へ上がるのが変わったファイルだけで済む。
- 一時ファイルは名前を "." で始める（generate.py はそれを公開しない）。

使い方:
    python export_tables.py [--out dist/daily] [--budget 40]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE_NAME = ".tables.json"
FORMAT = 1                  # 列や書き方を変えたら上げる（全部作り直す）
EPOCH = date(1870, 1, 1)    # NetCDF の time の起点（export_dist.py）
SAVE_EVERY = 5.0            # 控えと manifest を書く間隔（秒）

Q = "気象庁の品質情報。8 = 正常値、5 = 準正常値、4 = 資料不足値（統計に使うときは注意）"

# 列の定義。ファイルを作るときの型と、頁の列の表の両方がここから出る（2 か所に書くと
# 食い違う）。missing は「空欄（Parquet では null）が何を意味するか」
COLUMNS = (
    {"name": "date", "type": "date", "unit": "", "missing": "なし",
     "meaning": "観測の日（日本時間）。CSV では YYYY-MM-DD"},
    {"name": "station_code", "type": "int32", "unit": "", "missing": "なし",
     "meaning": "気象庁の地点番号（官署は 5 桁、アメダスは 4 桁以下の数）"},
    {"name": "station_name", "type": "string", "unit": "", "missing": "なし",
     "meaning": "地点の名前"},
    {"name": "tmax", "type": "float64", "unit": "℃", "missing": "値がない",
     "meaning": "日最高気温"},
    {"name": "tmin", "type": "float64", "unit": "℃", "missing": "値がない",
     "meaning": "日最低気温"},
    {"name": "tavg", "type": "float64", "unit": "℃", "missing": "値がない",
     "meaning": "日平均気温"},
    {"name": "precip", "type": "float64", "unit": "mm", "missing": "値がない（0 とは違う）",
     "meaning": "日降水量"},
    {"name": "sun", "type": "float64", "unit": "時間", "missing": "値がない",
     "meaning": "日照時間"},
    {"name": "tmax_time", "type": "int16", "unit": "分", "missing": "値がない",
     "meaning": "最高気温が出た時刻（0 時からの分）"},
    {"name": "tmin_time", "type": "int16", "unit": "分", "missing": "値がない",
     "meaning": "最低気温が出た時刻（0 時からの分）"},
    {"name": "tmax_q", "type": "int8", "unit": "", "missing": "情報がない",
     "meaning": "tmax の" + Q},
    {"name": "tmin_q", "type": "int8", "unit": "", "missing": "情報がない",
     "meaning": "tmin の" + Q},
    {"name": "tavg_q", "type": "int8", "unit": "",
     "missing": "気象庁の値ではなく、当サイトが毎正時の気温から計算した（値もないこともある）",
     "meaning": "tavg の" + Q},
    {"name": "precip_q", "type": "int8", "unit": "", "missing": "情報がない",
     "meaning": "precip の" + Q},
    {"name": "tavg_count", "type": "int8", "unit": "個", "missing": "当サイトの計算値ではない",
     "meaning": "当サイトが tavg を計算したときに使った時刻の数"},
    {"name": "precip_none", "type": "int8", "unit": "", "missing": "情報がない",
     "meaning": "1 = 降水の現象がなかった。0 で precip が 0.0 なら、降ったが量がごくわずか"},
)
KEY_COLUMNS = ("date", "station_code", "station_name")
VALUES = ("tmax", "tmin", "tavg", "precip", "sun")     # 全部欠測の行は落とす

# stations.csv の列（中身は stations.json と同じ）
STATION_COLUMN_DOCS = (
    ("station_code", "地点番号（日別の表と結ぶ鍵）"), ("station_name", "地点の名前"),
    ("kana", "読み"), ("amedas", "アメダスの地点番号"), ("pref", "府県・地方"),
    ("prec_no", "気象庁の府県番号"), ("lat", "緯度（度）"), ("lon", "経度（度）"),
    ("alt", "標高（m）"), ("active", "いまも観測していれば true"),
    ("first", "データのある最初の日"), ("last", "データのある最後の日"),
    ("path", "同じ地点の NetCDF の場所（/data/daily/ から）"),
)
STATION_COLUMNS = tuple(n for n, _ in STATION_COLUMN_DOCS)


def log(msg: str) -> None:
    print(f"[tables] {msg}", flush=True)


def value_columns() -> list[tuple[str, str]]:
    """NetCDF の 2 次元の変数から作る列の（名前, 型）。"""
    return [(c["name"], c["type"]) for c in COLUMNS if c["name"] not in KEY_COLUMNS]


def read_table(path: Path):
    """配布の NetCDF 1 本を、地点 → 日の順の表にする。"""
    import netCDF4
    import numpy as np
    import polars as pl

    with netCDF4.Dataset(path) as ds:
        ds.set_auto_maskandscale(False)
        codes = np.asarray(ds["station_code"][:], dtype=np.int32)
        names = np.asarray(ds["station_name"][:], dtype=object)
        days = np.asarray(ds["time"][:], dtype=np.int32)
        n_st, n_day = len(codes), len(days)
        raw, fill, scale = {}, {}, {}
        for name, _ in value_columns():
            v = ds[name]
            raw[name] = np.asarray(v[:, :]).ravel()
            fill[name] = v.getncattr("_FillValue")
            scale[name] = getattr(v, "scale_factor", None)

    keep = np.zeros(n_st * n_day, dtype=bool)
    for name in VALUES:
        keep |= raw[name] != fill[name]

    # NetCDF の日数（1870 年起点）を、polars の Date（1970 年起点）にする
    since_1970 = days - (date(1970, 1, 1) - EPOCH).days
    station = np.repeat(np.arange(n_st), n_day)[keep]
    cols = [
        pl.Series("date", np.tile(since_1970, n_st)[keep]).cast(pl.Date),
        pl.Series("station_code", codes[station]),
        pl.Series("station_name", names.tolist(), dtype=pl.String).gather(station),
    ]
    for name, typ in value_columns():
        a = raw[name][keep]
        missing = pl.Series(a == fill[name])
        if typ == "float64":
            # 0.1 を掛けると 35.7000…01 になるので、10 で割って一番近い値にする
            s = pl.Series(name, a.astype(np.float64) / round(1 / float(scale[name])))
        else:
            s = pl.Series(name, a.astype(np.int16 if typ == "int16" else np.int8))
        cols.append(s.to_frame().select(
            pl.when(~missing).then(pl.col(name)).alias(name)).to_series())
    return pl.DataFrame(cols)


def parquet_bytes(df, meta: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd", compression_level=9, metadata=meta)
    return buf.getvalue()


def csv_gz_bytes(df) -> bytes:
    text = df.write_csv(float_precision=1, line_terminator="\n")
    return gzip.compress(text.encode("utf-8"), compresslevel=6, mtime=0)


def stations_csv_bytes(stations: list[dict]) -> bytes:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(STATION_COLUMNS)
    for s in stations:
        row = {**s, "station_code": s.get("code"), "station_name": s.get("name")}
        if "active" in row:
            row["active"] = "true" if row["active"] else "false"
        w.writerow(["" if row.get(k) is None else row[k] for k in STATION_COLUMNS])
    return buf.getvalue().encode("utf-8")


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def entry_of(path: str, data: bytes) -> dict:
    return {"path": path, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def load_state(out: Path) -> dict:
    try:
        state = json.loads((out / STATE_NAME).read_text(encoding="utf-8"))
        if state.get("format") == FORMAT:
            return state
    except (OSError, ValueError):
        pass
    return {"format": FORMAT, "files": {}, "done_for": None}


def pending(out: Path) -> bool:
    """作る物が残っていそうなら True。generate.py が呼ぶかどうかを決める。

    manifest.json の更新時刻だけを見る。export_dist.py が走る（= NetCDF が変わりうる）と
    更新時刻が変わる。このスクリプトは manifest を書き直しても更新時刻を変えない。
    """
    try:
        return load_state(out).get("done_for") != (out / "manifest.json").stat().st_mtime_ns
    except OSError:
        return False        # manifest が無ければ、作る元も無い


def save(out: Path, state: dict, order: list[str]) -> None:
    """控えと manifest.json を書く。manifest の更新時刻は変えない。

    generate.py は manifest の更新時刻とストアの更新時刻を比べて書き出しを決める。
    ここで新しくすると、ストアの更新を見落とす。
    """
    path = out / "manifest.json"
    st = path.stat()
    old = path.read_text(encoding="utf-8")
    man = json.loads(old)
    man["tables"] = [{k: state["files"][p][k] for k in ("path", "bytes", "sha256")}
                     for p in order if p in state["files"] and (out / p).is_file()]
    text = json.dumps(man, ensure_ascii=False, indent=1)
    if text != old:
        write_atomic(path, text.encode("utf-8"))
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    write_atomic(out / STATE_NAME, json.dumps(state, sort_keys=True).encode("utf-8"))


def export(out: Path, budget: float) -> int:
    """作れるだけ作る。戻り値は残った本数。"""
    import netCDF4  # noqa: F401  無ければ最初に分かるように読み込んでおく
    import polars  # noqa: F401

    started = time.monotonic()
    manifest = out / "manifest.json"
    stamp = manifest.stat().st_mtime_ns
    man = json.loads(manifest.read_text(encoding="utf-8"))
    st_json = json.loads((out / "stations.json").read_text(encoding="utf-8"))
    meta = {"attribution": man["attribution"], "license": man["license"],
            "source": "気象庁ホームページ (https://www.jma.go.jp/)"}

    jobs: list[tuple[str, str]] = []        # (元の .nc, 作るファイル)
    for y in sorted(man["years"], key=lambda e: -e["year"]):
        jobs.append((y["path"], y["path"].removesuffix(".nc") + ".parquet"))
    for s in man["stations"]:
        jobs.append((s["path"], s["path"].removesuffix(".nc") + ".csv.gz"))
    order = ["stations.csv"] + [t for _, t in jobs]

    state = load_state(out)
    state["done_for"] = None
    files = state["files"]
    for p in set(files) - set(order):
        del files[p]

    data = stations_csv_bytes(st_json["stations"])
    target = out / "stations.csv"
    if not target.is_file() or target.read_bytes() != data:
        write_atomic(target, data)
    files["stations.csv"] = entry_of("stations.csv", data)

    # まだ 1 度も作っていないものから（途中の回でも、選べるファイルが早くそろう）
    jobs.sort(key=lambda j: j[1] in files)
    n_new = 0
    remaining = 0
    saved = time.monotonic()
    for src_path, dst_path in jobs:
        src, dst = out / src_path, out / dst_path
        if not src.is_file():
            continue
        st = src.stat()
        key = [st.st_size, st.st_mtime_ns]
        prev = files.get(dst_path)
        if prev and dst.is_file() and prev["src_stat"] == key:
            continue
        if time.monotonic() - started >= budget:
            remaining += 1
            continue
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if prev and dst.is_file() and prev["src_sha256"] == sha:
            prev["src_stat"] = key
            continue
        df = read_table(src)
        data = parquet_bytes(df, meta) if dst_path.endswith(".parquet") else csv_gz_bytes(df)
        if not dst.is_file() or dst.read_bytes() != data:
            write_atomic(dst, data)
            n_new += 1
        files[dst_path] = {**entry_of(dst_path, data), "src_stat": key, "src_sha256": sha}
        if time.monotonic() - saved >= SAVE_EVERY:
            save(out, state, order)
            saved = time.monotonic()

    if not remaining:
        state["done_for"] = stamp
    save(out, state, order)
    log(f"書いたもの {n_new} 本・残り {remaining} 本（{time.monotonic() - started:.0f} 秒）"
        + ("。残りは次の回に作ります" if remaining else ""))
    return remaining


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="配布用の NetCDF から Parquet・CSV を作る")
    ap.add_argument("--out", default="dist/daily")
    ap.add_argument("--budget", type=float, default=40.0,
                    help="この秒数を超えたら新しいファイルに取りかからない")
    args = ap.parse_args(argv)
    try:
        export(BASE / args.out, args.budget)
    except ImportError as e:
        log(f"ライブラリが無いので Parquet・CSV は作りません（{e}）")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
