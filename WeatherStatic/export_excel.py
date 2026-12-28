#!/usr/bin/env python3
"""人が開くための Excel（.xlsx）を、配布している物から作る。プログラムと AI 向けは NetCDF。

    dist/daily/months/{yyyy-mm}.xlsx     全国 × 1 か月。項目ごとに 1 シート（行 = 地点、列 = 1〜31 日）
    dist/daily/stations/{code}.xlsx      1 地点 × 全期間（前の月の終わりまで）。1 行 = 1 日
    dist/normals/normals.xlsx            月・年・日の平年値
    dist/stations/stations.xlsx          観測所の一覧と、番号が変わった記録

どの本も最初のシートは「説明」。CSV をやめたのは、文字コードをファイルに書けず、Excel で
地点名が化けるため。

export_tables.py と同じ決まりで、generate.py が別のプロセスで呼ぶ。持ち時間（--budget 秒）は
NetCDF とは別に持つ。元が変わった本だけ書き、同じ中身からは同じバイト列ができる（作成日時は
固定の日付）。XlsxWriter が無いサーバーでは何も作らない。

使い方:
    python export_excel.py [--base .] [--budget 40]
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import export_normals
from weatherlib import datasets

BASE = Path(__file__).resolve().parent
STATE_NAME = ".excel.json"          # dist/daily/ に置く（"." で始まる名前は公開されない）
FORMAT = 1                          # 本の作りを変えたら上げる
EPOCH = datetime.date(1870, 1, 1)   # NetCDF の time の起点（export_dist.py）
CREATED = datetime.datetime(2000, 1, 1)     # 作成日時を固定して、同じ中身なら同じバイト列にする
ELEMENTS = (("tmax", "最高気温", "℃"), ("tmin", "最低気温", "℃"), ("tavg", "平均気温", "℃"),
            ("precip", "降水量", "mm"), ("sun", "日照時間", "時間"))
NO_Q = {"sun"}                      # 品質の列が無い項目
LOW_COLOR = "#C00000"

ABOUT_COMMON = (
    "空欄は「観測していない」か「値がない」です。0 ではありません。",
    "出典: 気象庁ホームページ（https://www.jma.go.jp/）。気象庁のデータを編集・加工したものです。"
    "編集・加工の責任は AIseed にあり、気象庁が作成したものではありません。",
    "利用条件: " + datasets.LICENSE,
    datasets.NOT_FOR_SAFETY,
)
ABOUT_QUALITY = ("赤い文字の値は、観測が足りない値（気象庁の品質情報が 4 以下）です。"
                 "平均や順位の計算には入れないでください。")

STATION_HEADERS = {
    "station_code": "地点番号", "amedas": "アメダス番号", "name": "地点", "kana": "よみ", "romaji": "ローマ字",
    "pref": "府県・地方", "lat": "緯度(度)", "lon": "経度(度)", "alt": "標高(m)", "type": "種別の記号",
    "active": "観測中", "first": "日別値の最初の日", "last": "日別値の最後の日",
    "tmax_first": "最高気温の最初の日", "precip_first": "降水量の最初の日", "sun_first": "日照時間の最初の日",
    "has_daily": "日別値", "has_normals": "平年値", "has_normals_hourly": "時刻別の平年(推定)",
    "page": "このサイトの地点のページ", "jma_url": "気象庁の地点のページ",
}


def log(msg: str) -> None:
    print(f"[excel] {msg}", flush=True)


def available() -> bool:
    return importlib.util.find_spec("xlsxwriter") is not None


def paths(base: Path) -> dict[str, Path]:
    return {"daily": base / "dist" / "daily", "normals": base / "dist" / "normals",
            "stations": base / "dist" / "stations", "master": base / "master",
            "sqlite": base / "store" / "weather.sqlite"}


def _stat(p: Path):
    try:
        st = p.stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def stamp(base: Path) -> str:
    """元の物の指紋。これが前と同じで、残りが無ければ呼ばなくてよい。"""
    p = paths(base)
    return json.dumps([FORMAT, _stat(p["daily"] / "manifest.json"), _stat(p["stations"] / "stations.json"),
                       export_normals.signature(p["master"])])


def load_state(base: Path) -> dict:
    try:
        state = json.loads((paths(base)["daily"] / STATE_NAME).read_text(encoding="utf-8"))
        if state.get("format") == FORMAT:
            return state
    except (OSError, ValueError):
        pass
    return {"format": FORMAT, "done_for": None, "years": {}, "stations": {}, "books": {}}


def pending(base: Path) -> bool:
    if not available() or not (paths(base)["daily"] / "manifest.json").is_file():
        return False
    return load_state(base).get("done_for") != stamp(base)


def _key(*parts) -> str:
    h = hashlib.sha256(str(FORMAT).encode())
    for x in parts:
        h.update(x if isinstance(x, bytes) else json.dumps(x, ensure_ascii=False, sort_keys=True).encode())
    return h.hexdigest()


@contextmanager
def book(path: Path, about: list[str]):
    """本を 1 冊書く。最初のシートは「説明」。中身が同じなら置き換えない。"""
    import xlsxwriter

    from export_dist import write_if_changed

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    wb = xlsxwriter.Workbook(str(tmp), {"constant_memory": True, "strings_to_numbers": False,
                                        "strings_to_formulas": False, "strings_to_urls": False})
    wb.set_properties({"created": CREATED})
    ws = wb.add_worksheet("説明")
    ws.set_column(0, 0, 100, wb.add_format({"text_wrap": True, "valign": "top"}))
    for i, line in enumerate(about):
        ws.write_string(i, 0, line)
    yield wb
    wb.close()
    write_if_changed(tmp, path)


def _formats(wb):
    return (wb.add_format({"bold": True, "bottom": 1}), wb.add_format({"num_format": "0.0"}),
            wb.add_format({"num_format": "0.0", "font_color": LOW_COLOR}))


def _sheet(wb, title: str, head: list[str], head_format, frozen: int, widths: list[tuple[int, int, int]]):
    """見出しの行と、左の frozen 列を固定したシート。"""
    ws = wb.add_worksheet(title)
    for a, b, w in widths:
        ws.set_column(a, b, w)
    ws.freeze_panes(1, frozen)
    ws.write_row(0, 0, head, head_format)
    return ws


def _read(path: Path) -> dict:
    """配布の NetCDF の整数のままの値。次元の大きさは固定なので全体を読んでよい（export_months.py）。"""
    import netCDF4

    with netCDF4.Dataset(path) as ds:
        ds.set_auto_maskandscale(False)
        out = {"code": ds["station_code"][:], "name": ds["station_name"][:], "time": ds["time"][:]}
        for name, _, _ in ELEMENTS:
            out[name] = ds[name][:, :]
            out[name + "_fill"] = ds[name].getncattr("_FillValue")
            if name not in NO_Q:
                out[name + "_q"] = ds[name + "_q"][:, :]
    return out


def _values(d: dict, name: str, st: int, sel) -> tuple[list, list]:
    """1 地点の値（欠測は None）と、品質が足りないかどうか。"""
    fill = d[name + "_fill"]
    v = [None if x == fill else x / 10 for x in d[name][st, sel].tolist()]
    q = d[name + "_q"][st, sel].tolist() if name not in NO_Q else [-1] * len(v)
    return v, [0 <= x <= datasets.QUALITY_EXCLUDE_MAX for x in q]       # -1 は品質の情報が無い


# ---------------------------------------------------------------- 月ごと

def month_books(src: Path, out: Path, prefs: dict, done: dict) -> tuple[dict, int]:
    """1 年の .nc から、月ごとの本を作る。done は前回の {yyyy-mm: 指紋}。"""
    import numpy as np

    d = _read(src)
    days = [EPOCH + datetime.timedelta(days=int(t)) for t in d["time"]]
    codes = [int(c) for c in d["code"]]
    names = [str(n) for n in d["name"]]
    keys, n_new = {}, 0
    for month in range(1, 13):
        sel = np.array([i for i, x in enumerate(days) if x.month == month], dtype=int)
        if not len(sel):
            continue
        fields = [f for n, _, _ in ELEMENTS for f in (n, n + "_q") if f in d]
        have = {n: (d[n][:, sel] != d[n + "_fill"]).any(axis=1) for n, _, _ in ELEMENTS}
        if not any(h.any() for h in have.values()):
            continue
        ym = f"{days[sel[0]].year}-{month:02d}"
        keys[ym] = _key(ym, codes, names, [prefs.get(c, "") for c in codes], d["time"][sel].tobytes(),
                        *(d[f][:, sel].tobytes() for f in fields))
        path = out / f"{ym}.xlsx"
        if done.get(ym) == keys[ym] and path.is_file():
            continue
        first, last = days[sel[0]], days[sel[-1]]
        about = [f"全国の日別の観測データ {first.year}年{month}月",
                 f"入っている期間: {first.isoformat()} から {last.isoformat()} まで",
                 "項目ごとに 1 シート。1 行が 1 地点、列が日です: "
                 + "、".join(f"{ja}（{u}）" for n, ja, u in ELEMENTS if have[n].any()),
                 ABOUT_QUALITY, *ABOUT_COMMON]
        with book(path, about) as wb:
            bold, one, low = _formats(wb)
            for name, ja, unit in ELEMENTS:
                rows = np.nonzero(have[name])[0]
                if not len(rows):
                    continue
                ws = _sheet(wb, ja, ["地点番号", "府県・地方", "地点", *(f"{days[i].day}日" for i in sel)],
                            bold, 3, [(0, 0, 9), (1, 1, 12), (2, 2, 14), (3, 2 + len(sel), 6)])
                for r, st in enumerate(rows, 1):
                    ws.write_number(r, 0, codes[st])
                    ws.write_string(r, 1, prefs.get(codes[st], ""))
                    ws.write_string(r, 2, names[st])
                    for j, (v, bad) in enumerate(zip(*_values(d, name, st, sel)), 3):
                        if v is not None:
                            ws.write_number(r, j, v, low if bad else one)
                ws.autofilter(0, 0, len(rows), 2 + len(sel))
        n_new += 1
    return keys, n_new


# ---------------------------------------------------------------- 地点ごと

def cutoff_of(coverage: str) -> datetime.date:
    """地点ごとの本に入れる最後の日: データのそろった最後の月の終わり。"""
    end = datetime.date.fromisoformat(coverage.split("..")[1])
    if (end + datetime.timedelta(days=1)).month != end.month:
        return end
    return end.replace(day=1) - datetime.timedelta(days=1)


def station_book(src: Path, path: Path, cutoff: datetime.date, prev_key: str | None) -> tuple[str | None, str]:
    """1 地点の本。戻り値は（指紋。行が無ければ None, 元の最後の日）。"""
    import numpy as np

    d = _read(src)
    days = [EPOCH + datetime.timedelta(days=int(t)) for t in d["time"]]
    has = np.zeros(len(days), dtype=bool)
    for name, _, _ in ELEMENTS:
        has |= d[name][0] != d[name + "_fill"]
    sel = np.array([i for i in np.nonzero(has)[0] if days[i] <= cutoff], dtype=int)
    source_last = days[-1].isoformat()
    if not len(sel):
        path.unlink(missing_ok=True)
        return None, source_last
    code, name = int(d["code"][0]), str(d["name"][0])
    fields = [f for n, _, _ in ELEMENTS for f in (n, n + "_q") if f in d]
    key = _key(code, name, d["time"][sel].tobytes(), *(d[f][0, sel].tobytes() for f in fields))
    if key == prev_key and path.is_file():
        return key, source_last
    columns = []
    for n, ja, unit in ELEMENTS:
        values, bad = _values(d, n, 0, sel)
        if any(v is not None for v in values):
            columns.append((f"{ja}({unit})", values, bad))
    about = [f"{name}（地点番号 {code}）の日別の観測データ",
             f"入っている期間: {days[sel[0]].isoformat()} から {days[sel[-1]].isoformat()} まで",
             "この本は月に 1 回、前の月の終わりまでを入れます。今月の分は、月ごとの全国のファイルにあります。",
             "1 行が 1 日。日付は年・月・日の列です。値の無い日の行はありません。",
             "観測所の移転や測器の交換で、前後の値をそのまま比べられないことがあります。",
             ABOUT_QUALITY, *ABOUT_COMMON]
    with book(path, about) as wb:
        bold, one, low = _formats(wb)
        ws = _sheet(wb, "日別", ["年", "月", "日", *(c[0] for c in columns)], bold, 3,
                    [(0, 0, 7), (1, 2, 4), (3, 2 + len(columns), 15)])
        for r, i in enumerate(sel, 1):
            day = days[i]
            ws.write_number(r, 0, day.year)
            ws.write_number(r, 1, day.month)
            ws.write_number(r, 2, day.day)
            for j, (_, values, bad) in enumerate(columns, 3):
                if values[r - 1] is not None:
                    ws.write_number(r, j, values[r - 1], low if bad[r - 1] else one)
        ws.autofilter(0, 0, len(sel), 2 + len(columns))
    return key, source_last


# ---------------------------------------------------------------- 平年値と観測所

def normals_book(master: Path, path: Path) -> bool:
    """月・年・日の平年値。行は CSV や NetCDF と同じ関数から作る。元が無ければ False。"""
    monthly, annual, daily = [], [], []
    for nml in export_normals._load(master, "normals"):
        code, name = nml["code"], nml.get("name") or str(nml["code"])
        monthly += export_normals.monthly_rows(code, name, nml)
        row = export_normals.annual_row(code, name, nml)
        if row:
            annual.append(row)
        daily += export_normals.daily_rows(code, name, nml)
    if not (monthly or annual or daily):
        path.unlink(missing_ok=True)
        return False
    labels = [f"{ja}({u})" for _, ja, u in ELEMENTS]
    # 平年値の行の要素の順（tavg, tmax, …）を、本の列の順にする
    order = [datasets.NORMAL_ELEMENTS.index(n) for n, _, _ in ELEMENTS]
    about = ["平年値（1991〜2020 年の 30 年。気象庁の平年値）",
             "シート「月別」: 月の値。降水量と日照時間は月の合計。",
             "シート「年」: 気象庁が年として出した値。12 か月の合計とは少し違うことがあります。",
             "シート「日別」: 月日ごとの値。2 月 29 日は、元に値がある地点にだけあります。",
             "時刻別の平年（当サイトの推定）は入れていません。", *ABOUT_COMMON]
    with book(path, about) as wb:
        bold, one, _ = _formats(wb)
        for title, keys, rows in (("月別", ["月"], monthly), ("年", [], annual), ("日別", ["月", "日"], daily)):
            if not rows:
                continue
            lead = 2 + len(keys)
            ws = _sheet(wb, title, ["地点番号", "地点", *keys, *labels], bold, lead,
                        [(0, 0, 9), (1, 1, 14), (2, lead - 1, 4), (lead, lead + 4, 15)])
            for r, row in enumerate(rows, 1):
                ws.write_number(r, 0, row[0])
                ws.write_string(r, 1, row[1])
                for j in range(len(keys)):
                    ws.write_number(r, 2 + j, row[2 + j])
                for j, k in enumerate(order):
                    if row[lead + k] is not None:
                        ws.write_number(r, lead + j, row[lead + k], one)
            ws.autofilter(0, 0, len(rows), lead + 4)
    return True


def stations_book(listed: list[dict], changes: list, path: Path) -> None:
    columns = [c["name"] for c in datasets.STATIONS_COLUMNS]
    about = ["観測所の一覧",
             "シート「観測所」: 番号の対応、名前、位置、どのデータがあるか。○ は「ある」。",
             "日付は YYYY-MM-DD の文字です（1900 年より前の日付があるため）。"]
    if changes:
        about.append("シート「番号の変更」: 移転などでアメダス番号が変わった記録。")
    about += [*ABOUT_COMMON]
    with book(path, about) as wb:
        bold, _, _ = _formats(wb)

        def put(ws, r, j, v):
            if v is None or v is False or v == "":
                return
            if v is True:
                ws.write_string(r, j, "○")
            elif isinstance(v, (int, float)):
                ws.write_number(r, j, v)
            else:
                ws.write_string(r, j, str(v))

        ws = _sheet(wb, "観測所", [STATION_HEADERS.get(c, c) for c in columns], bold, 3,
                    [(0, len(columns) - 1, 14)])
        for r, s in enumerate(listed, 1):
            for j, c in enumerate(columns):
                put(ws, r, j, s.get(c))
        ws.autofilter(0, 0, len(listed), len(columns) - 1)
        if changes:
            head = {"station_code": "地点番号", "amedas": "アメダス番号", "valid_from": "記録を始めた日時",
                    "valid_to": "使われなくなった日時"}
            names = [c["name"] for c in datasets.CHANGES_COLUMNS]
            ws = _sheet(wb, "番号の変更", [head.get(c, c) for c in names], bold, 1, [(0, len(names) - 1, 22)])
            for r, row in enumerate(changes, 1):
                for j, v in enumerate(row):
                    put(ws, r, j, v)


# ---------------------------------------------------------------- まとめ

def export(base: Path, budget: float) -> int:
    """作れるだけ作る。戻り値は残った本の元（年・地点）の数。"""
    started = time.monotonic()
    p = paths(base)
    daily = p["daily"]
    now = stamp(base)
    man = json.loads((daily / "manifest.json").read_text(encoding="utf-8"))
    st_list = json.loads((daily / "stations.json").read_text(encoding="utf-8"))["stations"]
    pref_of = {s["prec_no"]: s["pref"] for s in st_list if s.get("prec_no") and s.get("pref")}
    prefs = {s["code"]: s.get("pref") or pref_of.get(s.get("prec_no")) or "" for s in st_list}
    pref_key = _key(sorted(prefs.items()))

    state = load_state(base)
    state["done_for"] = None
    saved = time.monotonic()

    def save():
        tmp = daily / f".{STATE_NAME}.tmp"
        tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        tmp.replace(daily / STATE_NAME)

    # 小さくてめったに変わらない 2 冊を先に
    sig = export_normals.signature(p["master"])
    target = p["normals"] / "normals.xlsx"
    if state["books"].get("normals") != sig or (not target.is_file() and state["books"].get("has_normals")):
        state["books"]["has_normals"] = normals_book(p["master"], target)
        state["books"]["normals"] = sig
        save()
    listed_path = p["stations"] / "stations.json"
    target = p["stations"] / "stations.xlsx"
    if listed_path.is_file():
        import export_stations
        listed = json.loads(listed_path.read_text(encoding="utf-8"))["stations"]
        changes = export_stations.amedas_log(p["sqlite"])
        key = _key(listed, changes)
        if state["books"].get("stations") != key or not target.is_file():
            stations_book(listed, changes, target)
            state["books"]["stations"] = key
            save()

    remaining = 0
    n_month = n_station = 0

    def out_of_time() -> bool:
        return time.monotonic() - started >= budget

    months_dir = daily / "months"
    sources = [y["path"] for y in sorted(man["years"], key=lambda e: -e["year"])]
    years = state["years"]
    for gone in set(years) - set(sources):
        for ym in years.pop(gone)["months"]:
            (months_dir / f"{ym}.xlsx").unlink(missing_ok=True)
    for src_path in sorted(sources, key=lambda s: s in years):       # まだ作っていない年から
        src = daily / src_path
        if not src.is_file():
            continue
        prev = years.get(src_path)
        key = [_stat(src), pref_key]
        if prev and prev["src"] == key and all((months_dir / f"{ym}.xlsx").is_file() for ym in prev["months"]):
            continue
        if out_of_time():
            remaining += 1
            continue
        keys, n = month_books(src, months_dir, prefs, prev["months"] if prev else {})
        n_month += n
        for ym in set(prev["months"] if prev else ()) - set(keys):
            (months_dir / f"{ym}.xlsx").unlink(missing_ok=True)
        years[src_path] = {"src": key, "months": keys}
        if time.monotonic() - saved >= 5:
            save()
            saved = time.monotonic()

    cutoff = cutoff_of(man["coverage"])
    done = state["stations"]
    sources = {s["path"]: s["code"] for s in man["stations"]}
    for gone in set(done) - set(sources):
        (daily / gone).with_suffix(".xlsx").unlink(missing_ok=True)
        del done[gone]
    for src_path in sorted(sources, key=lambda s: s in done):
        src = daily / src_path
        if not src.is_file():
            continue
        dst = src.with_suffix(".xlsx")
        prev = done.get(src_path)
        stat = _stat(src)
        # 元が同じでも、前に切り落とした日があって、区切りが進んだら見直す
        if (prev and prev["src"] == stat and (prev["cutoff"] == cutoff.isoformat() or prev["last"] <= prev["cutoff"])
                and (prev["key"] is None or dst.is_file())):
            continue
        if out_of_time():
            remaining += 1
            continue
        key, last = station_book(src, dst, cutoff, prev["key"] if prev else None)
        n_station += bool(key and (not prev or prev["key"] != key))
        done[src_path] = {"src": stat, "key": key, "last": last, "cutoff": cutoff.isoformat()}
        if time.monotonic() - saved >= 5:
            save()
            saved = time.monotonic()

    if not remaining:
        state["done_for"] = now
    save()
    log(f"月ごと {n_month} 冊・地点ごと {n_station} 冊を書き、残り {remaining}"
        f"（{time.monotonic() - started:.0f} 秒）" + ("。残りは次の回に作ります" if remaining else ""))
    return remaining


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="配布している物から Excel を作る")
    ap.add_argument("--base", default=str(BASE))
    ap.add_argument("--budget", type=float, default=40.0,
                    help="この秒数を超えたら新しい本に取りかからない")
    args = ap.parse_args(argv)
    if not available():
        log("XlsxWriter が無いので Excel は作りません")
        return 1
    export(Path(args.base), args.budget)
    return 0


if __name__ == "__main__":
    sys.exit(main())
