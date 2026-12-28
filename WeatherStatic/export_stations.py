#!/usr/bin/env python3
"""観測所の一覧と、1 地点を 1 回で読める JSON を作る（/data/stations.csv・/data/station/{code}.json）。

    dist/stations/
      stations.csv / stations.json    番号の対応・名前・位置・どのデータがあるか
      station_changes.csv             アメダス番号が変わった記録（amedas_log）
      station/{code}.json             観測所の情報・月別の平年値・直近 30 日・日別の記録・URL
      meta.json                       項目ごとの期間と地点数（実物から数えた値。catalog が使う）

元にするのは、**配っているファイル**（dist/daily/ の地点ごとの CSV と一覧）と、master/。
記録と期間を配布ファイルから計算するのは、使う人が同じファイルから確かめ直せるようにするため。

generate.py が別のプロセスとして呼ぶ。地点が多いので、次のようにする（export_tables.py と同じ考え）。
- 地点の CSV（sha256）・地点の情報・平年値が変わった地点だけ作り直す。
- 持ち時間（--budget 秒）を超えたら終え、残りは次の回に作る。
- 項目ごとの期間と地点数は、全地点が出そろったときにだけ書く（途中の数を「全体」として出さない）。
- 同じ中身なら同じバイト列（生成時刻を入れない）。

ページの URL は --origin、データファイルの URL は datasets.DATA_BASE（環境変数 WEATHER_DATA_BASE）。

使い方:
    python export_stations.py --origin https://weather.time-j.net [--budget 40]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import export_normals as en
from weatherlib import datasets

BASE = Path(__file__).resolve().parent
FORMAT = 2
STATE_NAME = ".state.json"
PAGES_NAME = ".pages.json"          # generate.py が書く {地点番号: "stations/jp/{slug}/"}
META_NAME = "meta.json"
ELEMS = datasets.NORMAL_ELEMENTS
QMAX = datasets.QUALITY_EXCLUDE_MAX
TOP = 10                            # 記録の上位の数
RECENT_DAYS = 30
SAVE_EVERY = 5.0


class Inputs:
    """元のファイルの置き場。"""

    def __init__(self, base: Path, out: Path):
        self.master = base / "master"
        self.daily = base / "dist" / "daily"
        self.sqlite = base / "store" / "weather.sqlite"
        self.out = out


def _read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def amedas_log(path: Path) -> list[tuple]:
    if not path.is_file():
        return []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute(
            "SELECT s.code, a.amedas, a.valid_from, a.valid_to FROM amedas_log a "
            "JOIN stations s ON s.row = a.row WHERE s.code IS NOT NULL "
            "ORDER BY s.code, a.valid_from, a.amedas").fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def signature(inp: Inputs, origin: str) -> str:
    """作り直すかどうかを決める指紋。地点の CSV の中身は manifest の sha256 で分かる。"""
    h = hashlib.sha256(f"{FORMAT}:{origin}:{datasets.DATA_BASE}".encode())
    for p in (inp.daily / "manifest.json", inp.daily / "stations.json", inp.out / PAGES_NAME):
        try:
            h.update(hashlib.sha256(p.read_bytes()).digest())
        except OSError:
            h.update(b"-")
    for p in (inp.master / "stations.json", inp.master / "station_codes.json"):
        if p.is_file():
            st = p.stat()
            h.update(f"{p.name}:{st.st_size}:{st.st_mtime_ns};".encode())
    h.update(en.signature(inp.master).encode())
    h.update(json.dumps(amedas_log(inp.sqlite)).encode())
    return h.hexdigest()


def pending(inp: Inputs, origin: str) -> bool:
    if not (inp.master / "stations.json").is_file():
        return False
    state = _read_json(inp.out / STATE_NAME) or {}
    return state.get("done_for") != signature(inp, origin)


# ---------------------------------------------------------------- 地点の一覧

def station_list(inp: Inputs, origin: str) -> list[dict]:
    """現行の地点（master/stations.json）と、日別値のある地点（廃止を含む）を合わせた一覧。"""
    master = _read_json(inp.master / "stations.json", {"stations": {}})["stations"]
    daily = (_read_json(inp.daily / "stations.json") or {}).get("stations", [])
    old = {}
    for e in (_read_json(inp.master / "station_codes.json") or {}).get("entries", []):
        try:
            old[int(e["block_no"])] = e
        except (KeyError, ValueError):
            pass
    manifest = _read_json(inp.daily / "manifest.json") or {}
    csvs = {t["path"] for t in manifest.get("tables", []) if t["path"].endswith(".csv.gz")}
    pref_of = {}
    for r in master.values():
        if (r.get("etrn") or {}).get("prec_no") is not None and r.get("pref"):
            pref_of[int(r["etrn"]["prec_no"])] = r["pref"]
    pages = _read_json(inp.out / PAGES_NAME) or {}
    normals = {int(p.stem) for p in (inp.master / "normals").glob("*.json")}
    hourly = {int(p.stem) for p in (inp.master / "normals_hourly").glob("*.json")}
    by_daily = {s["code"]: s for s in daily}
    codes = sorted(set(by_daily) | {int(c) for c in master})

    def first_of(*vals):
        return next((v for v in vals if v not in (None, "")), None)

    out = []
    for code in codes:
        m = master.get(str(code), {})
        d = by_daily.get(code, {})
        o = old.get(code, {})
        etrn = m.get("etrn") or {}
        prec = etrn.get("prec_no", d.get("prec_no", o.get("prec_no")))
        block = etrn.get("block_no") or o.get("block_no")
        out.append({
            "station_code": code,
            "amedas": first_of(m.get("amedas"), d.get("amedas")),
            "name": first_of(m.get("name"), d.get("name"), o.get("name"), str(code)),
            "kana": first_of(m.get("kana"), d.get("kana"), o.get("kana")),
            "romaji": m.get("en") or None,
            "pref": first_of(m.get("pref"), d.get("pref"),
                             pref_of.get(int(prec)) if prec is not None else None),
            "lat": first_of(m.get("lat"), d.get("lat"), o.get("lat")),
            "lon": first_of(m.get("lon"), d.get("lon"), o.get("lon")),
            "alt": first_of(m.get("alt"), d.get("alt"), o.get("alt")),
            "type": m.get("type") or None,
            "active": bool(m) or bool(d.get("active")),
            "first": d.get("first"),
            "last": d.get("last"),
            "has_daily": f"stations/{code}.csv.gz" in csvs,
            "has_normals": code in normals,
            "has_normals_hourly": code in hourly,
            "page": f"{origin}/{pages[str(code)]}" if str(code) in pages else None,
            "jma_url": ("https://www.data.jma.go.jp/stats/etrn/index.php"
                        f"?prec_no={prec}&block_no={block}&year=&month=&day=&view="
                        if prec is not None and block else None),
        })
    return out


def element_firsts(elements: dict | None) -> dict:
    """項目ごとの、値がある最初の日。気温だけ古くからあり、雨・日照は最近からの地点が多い。"""
    return {f"{e}_first": ((elements or {}).get(e) or {}).get("first") for e in ("tmax", "precip", "sun")}


def stations_csv(rows: list[dict]) -> bytes:
    names = datasets.names(datasets.STATIONS_COLUMNS)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(names)
    for s in rows:
        w.writerow(["" if s.get(k) is None else
                    ("true" if s[k] else "false") if isinstance(s[k], bool) else s[k] for k in names])
    return buf.getvalue().encode("utf-8")


def changes_csv(rows: list[tuple]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(datasets.names(datasets.CHANGES_COLUMNS))
    w.writerows([["" if v is None else v for v in r] for r in rows])
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------- 1 地点の日別値

def daily_summary(csv_gz: Path) -> dict:
    """配布の CSV 1 本から、項目ごとの期間・記録・直近 30 日を作る。

    品質が QMAX 以下の値は、期間の数え方と記録に使わない（サイトの決まり。空欄の品質は使う）。"""
    with gzip.open(csv_gz, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        head = next(r)
        rows = list(r)
    ix = {n: i for i, n in enumerate(head)}
    di = ix["date"]
    elements, values = {}, {}
    for e in ELEMS:
        i, q = ix[e], ix.get(f"{e}_q")
        got = []
        for row in rows:
            v = row[i]
            if not v:
                continue
            if q is not None and row[q] and int(row[q]) <= QMAX:
                continue
            got.append((float(v), row[di]))
        values[e] = got
        elements[e] = {"first": got[0][1], "last": got[-1][1], "days": len(got)} if got else None

    def top(pairs, high: bool):
        # 同じ値は、早い日を先に
        ordered = sorted(pairs, key=lambda p: (-p[0] if high else p[0], p[1]))
        return [{"value": v, "date": d} for v, d in ordered[:TOP]]

    records = {"note": ("当サイトが配布の日別値から計算したもの。品質が 4 以下の値は除く。"
                        "気象庁の公式の「観測史上」の値とは一致しないことがある（移転・測器の変更を区別していない）。")}
    for key, e, high, unit in (("tmax_highest", "tmax", True, "℃"), ("tmin_lowest", "tmin", False, "℃"),
                               ("precip_highest", "precip", True, "mm")):
        el = elements[e]
        pairs = [p for p in values[e] if p[0] > 0] if e == "precip" else values[e]
        records[key] = {"unit": unit, "period": f"{el['first']}/{el['last']}" if el else None,
                        "list": top(pairs, high)}

    cols = [c for c in ("date", "tmax", "tmax_q", "tmin", "tmin_q", "tavg", "tavg_q",
                        "precip", "precip_q", "sun") if c in ix]

    def num(c, v):
        if c == "date":
            return v
        if not v:
            return None
        return int(v) if c.endswith("_q") else float(v)

    recent = []
    if rows:
        since = (date.fromisoformat(rows[-1][di]) - timedelta(days=RECENT_DAYS - 1)).isoformat()
        recent = [[num(c, row[ix[c]]) for c in cols] for row in rows if row[di] >= since]
    return {"elements": elements, "records": records,
            "recent": {"note": "日別値の直近 30 日分（値の無い日は行が無い）。null は値なし。"
                               "_q は品質（8 正常、5 準正常、4 以下は資料不足）",
                       "columns": cols, "rows": recent}}


def normals_monthly(master: Path, code: int) -> dict | None:
    nml = _read_json(master / "normals" / f"{code}.json")
    if not nml:
        return None
    names = datasets.names(datasets.NORMALS_MONTHLY_COLUMNS)[2:]
    months = [dict(zip(names, r[2:])) for r in en.monthly_rows(code, "", nml)]
    year = en.annual_row(code, "", nml)
    return {"period": "1991-2020", "source": "気象庁の平年値", "unit": "℃・mm・時間",
            "months": months, "annual": dict(zip(ELEMS, year[2:])) if year else None}


def station_json(inp: Inputs, s: dict) -> tuple[bytes, dict | None]:
    code = s["station_code"]
    summary = daily_summary(inp.daily / "stations" / f"{code}.csv.gz") if s["has_daily"] else None
    files = {}
    if s["has_daily"]:
        files["daily_csv"] = datasets.data_url(f"daily/stations/{code}.csv.gz")
        files["daily_netcdf"] = datasets.data_url(f"daily/stations/{code}.nc")
        files["download_page"] = f"{datasets.SITE_ORIGIN}/data/download/?station={code}"
    if s["page"]:
        files["page"] = s["page"]
    body = {
        "schema_version": datasets.SCHEMA_VERSION,
        **{k: s[k] for k in ("station_code", "amedas", "name", "kana", "romaji", "pref", "lat", "lon",
                             "alt", "type", "active", "first", "last", "jma_url")},
        "attribution": datasets.ATTRIBUTION,
        "license": datasets.LICENSE,
        "citation": datasets.CITATION.format(what="観測データ"),
        "quality_rule": datasets.CONVENTIONS["quality"],
        "elements": summary["elements"] if summary else None,
        "normals_monthly": normals_monthly(inp.master, code),
        "recent": summary["recent"] if summary else None,
        "records": summary["records"] if summary else None,
        "files": files,
    }
    return (json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            summary["elements"] if summary else None)


# ---------------------------------------------------------------- 全体

def aggregate(done: dict, coverage_end: str | None) -> dict:
    """項目ごとの地点数と期間。「最近になって始まった地点」の数も出す（雨だけの地点や日照）。"""
    recent_from = ((date.fromisoformat(coverage_end) - timedelta(days=365)).isoformat()
                   if coverage_end else None)
    elements = {}
    for e in ELEMS:
        got = [f["elements"][e] for f in done.values() if f.get("elements") and f["elements"].get(e)]
        if not got:
            continue
        firsts = [g["first"] for g in got]
        recent = [x for x in firsts if recent_from and x >= recent_from]
        elements[e] = {"stations": len(got), "first": min(firsts),
                       "last": max(g["last"] for g in got),
                       "recent_only": len(recent), "recent_first": min(recent) if recent else None}
    return elements


def export(inp: Inputs, origin: str, budget: float) -> int:
    """作れるだけ作る。戻り値は残った地点数。"""
    started = time.monotonic()
    out = inp.out
    (out / "station").mkdir(parents=True, exist_ok=True)
    sig = signature(inp, origin)
    state = _read_json(out / STATE_NAME) or {}
    if state.get("format") != FORMAT:
        state = {}
    done: dict = state.get("files", {})

    rows = station_list(inp, origin)
    manifest = _read_json(inp.daily / "manifest.json") or {}
    sha = {t["path"]: t["sha256"] for t in manifest.get("tables", [])}
    changes = amedas_log(inp.sqlite)
    en.write_if_changed(out / "station_changes.csv", changes_csv(changes))

    keys = {}
    for s in rows:
        code = str(s["station_code"])
        nml = inp.master / "normals" / f"{code}.json"
        st = nml.stat() if nml.is_file() else None
        keys[code] = hashlib.sha256(json.dumps(
            [s, sha.get(f"stations/{code}.csv.gz"), st and (st.st_size, st.st_mtime_ns),
             datasets.DATA_BASE, datasets.SITE_ORIGIN, datasets.SCHEMA_VERSION],
            ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    for code in set(done) - set(keys):
        del done[code]
    for p in (out / "station").glob("*.json"):
        if p.stem not in keys:
            p.unlink()

    def save(complete_for):
        en.write_if_changed(out / STATE_NAME, json.dumps(
            {"format": FORMAT, "files": done, "done_for": complete_for}, sort_keys=True).encode("utf-8"))

    todo = [s for s in rows
            if done.get(str(s["station_code"]), {}).get("key") != keys[str(s["station_code"])]
            or not (out / "station" / f"{s['station_code']}.json").is_file()]
    todo.sort(key=lambda s: str(s["station_code"]) in done)     # まだ 1 度も作っていない地点から
    saved = time.monotonic()
    n = 0
    for s in todo:
        if time.monotonic() - started >= budget:
            break
        code = str(s["station_code"])
        data, elements = station_json(inp, s)
        en.write_if_changed(out / "station" / f"{code}.json", data)
        done[code] = {"key": keys[code], "elements": elements}
        n += 1
        if time.monotonic() - saved >= SAVE_EVERY:
            save(None)
            saved = time.monotonic()

    # 一覧は最後に書く。項目ごとの始まりは、地点の JSON を作るときに数えた値を使う
    # （まだ数えていない地点は空欄。最初の公開の直後の 1〜2 回だけ）
    listed = [{**s, **element_firsts(done.get(str(s["station_code"]), {}).get("elements"))} for s in rows]
    en.write_if_changed(out / "stations.csv", stations_csv(listed))
    en.write_if_changed(out / "stations.json", json.dumps(
        {"attribution": datasets.ATTRIBUTION, "license": datasets.LICENSE,
         "columns": [{k: c[k] for k in ("name", "unit", "meaning")} for c in datasets.STATIONS_COLUMNS],
         "stations": listed}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    remaining = len(todo) - n
    with_daily = [s for s in rows if s["first"]]
    # 日別値のある地点の CSV がまだ出そろっていないうちは、項目ごとの数を出さない
    complete = not remaining and all(s["has_daily"] for s in with_daily)
    coverage = manifest.get("coverage")
    meta = {
        "stations": len(rows),
        "active": sum(1 for s in rows if s["active"]),
        "with_daily": len(with_daily),
        "with_normals": sum(1 for s in rows if s["has_normals"]),
        "with_normals_hourly": sum(1 for s in rows if s["has_normals_hourly"]),
        "codes_5digit": sum(1 for s in rows if s["station_code"] >= 10000),
        "changes": len(changes),
        "complete": complete,
        "elements": aggregate(done, coverage.split("..")[1] if coverage else None) if complete else None,
    }
    en.write_if_changed(out / META_NAME, json.dumps(meta, ensure_ascii=False, sort_keys=True,
                                                    indent=1).encode("utf-8"))
    save(sig if not remaining else None)
    print(f"[stations] 一覧 {len(rows)} 地点・地点の JSON を {n} 本書き、残り {remaining} 本"
          f"（{time.monotonic() - started:.0f} 秒）", flush=True)
    return remaining


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="観測所の一覧と、地点ごとの JSON を作る")
    ap.add_argument("--origin", default=datasets.SITE_ORIGIN, help="ページの URL の元")
    ap.add_argument("--base", default=str(BASE))
    ap.add_argument("--out", default="dist/stations")
    ap.add_argument("--budget", type=float, default=40.0)
    args = ap.parse_args(argv)
    base = Path(args.base)
    export(Inputs(base, base / args.out), args.origin.rstrip("/"), args.budget)
    return 0


if __name__ == "__main__":
    sys.exit(main())
