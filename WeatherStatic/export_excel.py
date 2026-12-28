#!/usr/bin/env python3
"""人が開くための Excel（.xlsx）を、配布している物から作る。プログラムと AI 向けは NetCDF。

    dist/daily/months/{yyyy-mm}.xlsx     全国 × 1 か月。項目ごとに 1 シート（行 = 地点、列 = 1〜31 日）
    dist/daily/stations/{code}.xlsx      1 地点 × 全期間（前の月の終わりまで）。1 行 = 1 日
    dist/normals/normals.xlsx            月・年・日の平年値
    dist/stations/stations.xlsx          観測所の一覧と、番号が変わった記録

どの本も最初のシートは「説明」。CSV をやめたのは、文字コードをファイルに書けず、Excel で
地点名が化けるため。

書き出しは officework（0.23.0 以上。aiseed office のエンジン）と polars。表は write_df でまとめて
置き、書式（小数 1 桁・赤い文字）は**全部のシートを置いた後で**付ける。表を置く・書式を付けるを
シートごとに交互にすると、2 枚目からの書式付けがセル数の 2 乗で遅くなる（0.23.0）。

export_tables.py と同じ決まりで、generate.py が別のプロセスで呼ぶ。持ち時間（--budget 秒）は
NetCDF とは別に持つ。元が変わった本だけ書き、同じ中身からは同じバイト列ができる（作成日時は
固定の日付）。officework か polars が無いサーバーでは何も作らない。

使い方:
    python export_excel.py [--base .] [--budget 40]
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.metadata
import importlib.util
import json
import sys
import time
import types
from pathlib import Path

import export_normals
from weatherlib import datasets

BASE = Path(__file__).resolve().parent
STATE_NAME = ".excel.json"          # dist/daily/ に置く（"." で始まる名前は公開されない）
FORMAT = 1                          # 本の作りを変えたら上げる
EPOCH = datetime.date(1870, 1, 1)   # NetCDF の time の起点（export_dist.py）
NEEDS = (0, 23)                     # officework の版（write_df は古い版に無い）
ELEMENTS = (("tmax", "最高気温", "℃"), ("tmin", "最低気温", "℃"), ("tavg", "平均気温", "℃"),
            ("precip", "降水量", "mm"), ("sun", "日照時間", "時間"))
NO_Q = {"sun"}                      # 品質の列が無い項目
LOW_COLOR = "C00000"           # "#" を付けると officework 0.23.0 は読めない XML を書く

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
    if importlib.util.find_spec("polars") is None or importlib.util.find_spec("officework") is None:
        return False
    try:
        version = importlib.metadata.version("officework")
        return tuple(int(x) for x in version.split(".")[:2]) >= NEEDS
    except (importlib.metadata.PackageNotFoundError, ValueError):
        return False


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


def table(title: str, columns: dict, *, freeze: int, widths: list, one: tuple = (), low: list = ()) -> dict:
    """1 枚のシート。columns は 見出し → (polars の型名, 値の並び)。freeze は左に固定する列の数、
    one は小数 1 桁で見せる列の番号（0 始まり）、low は赤い文字にする（行, 列）（行は見出しを除く 0 始まり）。"""
    return {"title": title, "columns": columns, "freeze": freeze, "widths": widths, "one": tuple(one),
            "low": list(low)}


def _letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def write_book(path: Path, about: list[str], tables: list[dict]) -> None:
    """本を 1 冊書く。最初のシートは「説明」。中身が同じなら置き換えない。"""
    import polars as pl
    from officework import Workbook
    from officework.styles import Font

    from export_dist import write_if_changed

    wb = Workbook()
    ws = wb.active
    ws.title = "説明"
    ws.write_df(pl.DataFrame({"説明": about}))
    ws.column_dimensions["A"].width = 100
    sheets = []
    for n, t in enumerate(tables, 1):
        ws = wb.create_sheet(t["title"])
        df = pl.DataFrame([pl.Series(head, values, dtype=getattr(pl, typ), strict=False)
                           for head, (typ, values) in t["columns"].items()])
        ws.write_df(df)
        ws.freeze_panes = f"{_letter(t['freeze'])}2"
        for i, width in enumerate(t["widths"]):
            ws.column_dimensions[_letter(i)].width = width
        # 表にすると、見出しで絞り込みと並べ替えができる
        ws.add_table(types.SimpleNamespace(displayName=f"t{n}",
                                           ref=f"A1:{_letter(df.width - 1)}{df.height + 1}"))
        sheets.append((ws, t))
    red = Font(color=LOW_COLOR)
    for ws, t in sheets:            # 書式は、全部のシートを置いた後で（モジュールの先頭を参照）
        columns = list(t["columns"].values())
        for j in t["one"]:
            for r, v in enumerate(columns[j][1], 2):
                if v is not None:
                    ws.cell(r, j + 1).number_format = "0.0"
        for r, j in t["low"]:
            ws.cell(r + 2, j + 1).font = red
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.xlsx")          # 保存先の形は拡張子で決まる
    wb.save(tmp)
    write_if_changed(tmp, path)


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
        tables = []
        for name, ja, unit in ELEMENTS:
            rows = np.nonzero(have[name])[0]
            if not len(rows):
                continue
            values = [_values(d, name, st, sel) for st in rows]
            columns = {"地点番号": ("Int32", [codes[st] for st in rows]),
                       "府県・地方": ("String", [prefs.get(codes[st]) or None for st in rows]),
                       "地点": ("String", [names[st] for st in rows])}
            for j, i in enumerate(sel):
                columns[f"{days[i].day}日"] = ("Float64", [v[j] for v, _ in values])
            tables.append(table(ja, columns, freeze=3, widths=[11, 12, 14, *[6] * len(sel)],
                                one=range(3, 3 + len(sel)),
                                low=[(r, j + 3) for r, (v, bad) in enumerate(values)
                                     for j, b in enumerate(bad) if b and v[j] is not None]))
        write_book(path, about, tables)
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
    sheet = {"年": ("Int32", [days[i].year for i in sel]), "月": ("Int32", [days[i].month for i in sel]),
             "日": ("Int32", [days[i].day for i in sel])}
    for label, values, _ in columns:
        sheet[label] = ("Float64", values)
    write_book(path, about, [table(
        "日別", sheet, freeze=3, widths=[7, 5, 5, *[16] * len(columns)], one=range(3, 3 + len(columns)),
        low=[(r, j + 3) for j, (_, values, bad) in enumerate(columns)
             for r, b in enumerate(bad) if b and values[r] is not None])])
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
    tables = []
    for title, keys, rows in (("月別", ["月"], monthly), ("年", [], annual), ("日別", ["月", "日"], daily)):
        if not rows:
            continue
        lead = 2 + len(keys)
        columns = {"地点番号": ("Int32", [r[0] for r in rows]), "地点": ("String", [r[1] for r in rows])}
        for j, k in enumerate(keys):
            columns[k] = ("Int32", [r[2 + j] for r in rows])
        for label, k in zip(labels, order):
            columns[label] = ("Float64", [r[lead + k] for r in rows])
        tables.append(table(title, columns, freeze=lead, widths=[11, 14, *[5] * len(keys), *[16] * 5],
                            one=range(lead, lead + 5)))
    write_book(path, about, tables)
    return True


def stations_book(listed: list[dict], changes: list, path: Path) -> None:
    columns = [c["name"] for c in datasets.STATIONS_COLUMNS]
    about = ["観測所の一覧",
             "シート「観測所」: 番号の対応、名前、位置、どのデータがあるか。○ は「ある」。",
             "日付は YYYY-MM-DD の文字です（1900 年より前の日付があるため）。"]
    if changes:
        about.append("シート「番号の変更」: 移転などでアメダス番号が変わった記録。")
    about += [*ABOUT_COMMON]
    def column(values: list):
        """○ と空欄の列（真偽）、数の列、文字の列。"""
        got = [v for v in values if v is not None and v != ""]
        if got and all(isinstance(v, bool) for v in got):
            return "String", ["○" if v else None for v in values]
        if got and all(isinstance(v, (int, float)) for v in got):
            kind = "Int64" if all(isinstance(v, int) for v in got) else "Float64"
            return kind, [None if v == "" else v for v in values]
        return "String", [None if v is None or v == "" else str(v) for v in values]

    tables = [table("観測所", {STATION_HEADERS.get(c, c): column([s.get(c) for s in listed]) for c in columns},
                    freeze=3, widths=[14] * len(columns))]
    if changes:
        head = {"station_code": "地点番号", "amedas": "アメダス番号", "valid_from": "記録を始めた日時",
                "valid_to": "使われなくなった日時"}
        names = [c["name"] for c in datasets.CHANGES_COLUMNS]
        tables.append(table("番号の変更", {head.get(c, c): column([row[j] for row in changes])
                                      for j, c in enumerate(names)}, freeze=1, widths=[22] * len(names)))
    write_book(path, about, tables)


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
        log("officework（0.23.0 以上）か polars が無いので Excel は作りません")
        return 1
    export(Path(args.base), args.budget)
    return 0


if __name__ == "__main__":
    sys.exit(main())
