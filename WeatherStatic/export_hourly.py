#!/usr/bin/env python3
"""手元の時別値から、ダウンロードの頁（/data/download/）が読むファイルを作る。Cloudflare R2 に置く。

    dist/hourly/
      {code}/{yyyy}.csv.gz   1 地点 × 1 年（1 行 = 1 時間。1 月 1 日 1 時〜翌年 1 月 1 日 0 時）
      index.json             地点・項目ごとの、値がある年の範囲
      README.txt             列と出典の説明（人と AI 向け）

入力（どちらも、無くても途中でもよい。あるものだけを出す）
    data/hourly_obs/{code}/{y0}-{y1}.npz          気温 1991〜2020（fetch_hourly_obs.py、deb2）
    data/obsdl/*-hour/{code}/{y0}-{y1}.csv.gz     気象庁の CSV そのまま（fetch_obsdl.py）

気象庁の CSV の項目は、列の番号ではなく見出しの名前で見分ける。どの項目をどう組み合わせて
取っても読めて、項目を増やすときは ELEMENTS に 1 行足すだけで済むようにするため
（出力の列は、あとから変わらないように、まだ無い項目も最初から置いてある）。

同じ時刻が 2 つの入力にあるときは、npz より obsdl の CSV を、値か品質情報があるほうを採る。
obsdl は後から取るので、気象庁の訂正（欠測への変更を含む）が入っているため。

約 911 地点 × 50 年 = 4 万 5 千本になるので、次のようにする。
- 地点ごとに全コアで並べて作る。
- 入力（大きさと更新時刻）が前と同じ地点は、読みもしない。控えは dist/.hourly.state.json
  （R2 へ上げるフォルダーの外に置く）。
- 同じ中身なら同じバイト列にし（gzip の mtime は 0、生成時刻は入れない）、変わったファイルだけを
  書き換える。cf-publish が上げるのも、変わったものだけになる。
- 一時ファイルは名前を "." で始める（cf-publish は上げない）。

使い方
    python export_hourly.py [--data data] [--out dist/hourly] [--stations stations.json] [--jobs N]
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date
from functools import lru_cache
from itertools import repeat
from pathlib import Path

import numpy as np

from export_dist import ATTRIBUTION, LICENSE

BASE = Path(__file__).resolve().parent
FORMAT = 1              # 列や書き方を変えたら上げる（全部作り直す）
SAVE_EVERY = 5.0        # 控えを書く間隔（秒）。途中で止めても、次は続きから
FILL = -32768           # 欠測（値は ×10 の整数で持つ。気圧 1100 hPa も int16 に収まる）

# 出力の列の id、気象庁の CSV の見出し、単位、説明。項目を増やすときはここに 1 行足す。
# 風向は見出しが「風速(m/s)」で、下の段に「風向」と書いてあるので、見出し "風向" として扱う
ELEMENTS = (
    ("temp", "気温(℃)", "℃", "その時刻の気温"),
    ("precip", "降水量(mm)", "mm", "前 1 時間の降水量の合計"),
    ("sun", "日照時間(時間)", "時間", "前 1 時間の日照時間"),
    ("wind_speed", "風速(m/s)", "m/s", "風速（その時刻までの 10 分平均）"),
    ("wind_dir", "風向", "", "風向（16 方位の日本語。風が弱いときは「静穏」）"),
    ("humidity", "相対湿度(％)", "%", "相対湿度"),
    ("pressure", "現地気圧(hPa)", "hPa", "現地の気圧"),
)
IDS = tuple(e[0] for e in ELEMENTS)
HEADER_ID = {e[1]: e[0] for e in ELEMENTS}
TEXT = "wind_dir"       # 数ではなく文字の項目
DIRECTIONS = ("静穏", "北", "北北東", "北東", "東北東", "東", "東南東", "南東", "南南東",
              "南", "南南西", "南西", "西南西", "西", "西北西", "北西", "北北西")
COLUMNS = ("time", "station_code", "station_name", *IDS, *(f"{i}_q" for i in IDS), "temp_homog")


def column_docs() -> list[dict]:
    q = "気象庁の品質情報。8 = 正常値、5 = 準正常値、4 = 資料不足値、2 = 疑問値、1 = 欠測"
    cols = [("time", "", "日本時間 YYYY-MM-DDTHH:MM。その時刻「まで」の値。24 時は翌日の 00:00", "なし"),
            ("station_code", "", "気象庁の地点番号（官署は 5 桁、アメダスは 4 桁以下の数）", "なし"),
            ("station_name", "", "地点の名前", "なし")]
    cols += [(i, unit, meaning, "値がない（欠測、観測していない、まだ取り込んでいない）。0 ではない")
             for i, _, unit, meaning in ELEMENTS]
    cols += [(f"{i}_q", "", f"{i} の{q}", "品質情報がない") for i in IDS]
    cols.append(("temp_homog", "", "気温の均質番号。移転や測器の変更で変わる（番号が違う期間は単純に比べられない）",
                 "気温の値がない"))
    return [dict(zip(("name", "unit", "meaning", "missing"), c)) for c in cols]


def readme() -> str:
    cols = "\n".join(f"  {c['name']}" + (f" [{c['unit']}]" if c["unit"] else "") + f": {c['meaning']}"
                     for c in column_docs())
    return f"""気象庁の 1 時間ごとの観測値（地点 × 年の CSV）

ファイル
  index.json              地点ごと・項目ごとの、値がある年の範囲
  {{地点番号}}/{{年}}.csv.gz    1 地点 × 1 年。gzip の CSV、UTF-8、1 行 = 1 時間
                          1 月 1 日 01:00 から、翌年 1 月 1 日 00:00 まで
  地点の一覧（名前・位置）: https://weather.time-j.net/data/daily/stations.json

列
{cols}

注意
  - 空欄は値がないという意味です。0 として扱わないでください。
  - 品質情報が 4 以下の値は、統計に入れないでください。
  - 項目と地点と年代で、値の有無が違います。index.json を見てください。
  - 値の無い年のファイルはありません。

読み方の例（Python）
  pandas.read_csv(URL, parse_dates=["time"], storage_options={{"User-Agent": "my-analysis"}})

出典と利用条件
  {ATTRIBUTION}
  {LICENSE}
"""


# ---------------------------------------------------------------- 読む

class Memo(dict):
    """同じ文字列・同じ数が何万回も出るので、変換は 1 回だけにする。"""

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def __missing__(self, key):
        self[key] = v = self.fn(key)
        return v


def _tenths(s: str) -> int:
    return int(round(float(s) * 10)) if s.strip() else FILL


def _flag(s: str) -> int:
    return int(s) if s.strip() else -1


def _direction(s: str) -> int:
    # 知らない書き方は黙って落とさず、失敗にする（"北 )" などの印が混ざったら直す必要がある）
    return DIRECTIONS.index(s) if s else FILL


def parse_csv(text: str) -> tuple[list[str], dict[str, dict[str, list[str]]], list[str]]:
    """気象庁の CSV → (時刻の列, {項目: {"v"/"q"/"h": 文字の列}}, 知らない項目の見出し)。

    見出しは「ダウンロードした時刻」、空行、地点名、項目名（年月日時の行）と続き、その下の段に
    風向・品質情報・均質番号・現象なし情報の区別がある。段の数は取った項目で変わる。
    """
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if ln[:1].isdigit() and "/" in ln[:8]), len(lines))
    head = [ln.split(",") for ln in lines[:start]]
    top = next((i for i, r in enumerate(head) if r and r[0] == "年月日時"), None)
    if top is None:
        raise ValueError("気象庁の CSV の見出しがありません")
    names = head[top]
    width = len(names)
    rows = [ln.split(",") for ln in lines[start:] if ln]
    if any(len(r) != width for r in rows):
        raise ValueError("列の数がそろっていません")
    cols = list(zip(*rows)) if rows else [()] * width
    found: dict[str, dict[str, list[str]]] = {}
    unknown: list[str] = []
    for c in range(1, width):
        labels = {r[c] for r in head[top + 1:] if c < len(r) and r[c]}
        eid = "wind_dir" if "風向" in labels else HEADER_ID.get(names[c])
        if eid is None:
            if names[c] not in unknown:
                unknown.append(names[c])
            continue
        if "現象なし情報" in labels:       # 値は 0 と書いてあるので、そのまま 0 として使える
            continue
        kind = "q" if "品質情報" in labels else "h" if "均質番号" in labels else "v"
        found.setdefault(eid, {})[kind] = cols[c]
    return list(cols[0]), found, unknown


def read_obsdl(path: Path, base: int, n: int) -> tuple[dict, list[str]]:
    """obsdl の CSV 1 本 → {項目: (位置, 値, 品質, 均質)}。base は配列の先頭の日（序数）。"""
    times, found, unknown = parse_csv(gzip.decompress(path.read_bytes()).decode("cp932"))
    day = Memo(lambda s: date(*map(int, s.split("/"))).toordinal())
    hour = Memo(lambda s: int(s.split(":")[0]))
    pos = np.empty(len(times), np.int64)
    for i, t in enumerate(times):
        d, _, hms = t.partition(" ")
        pos[i] = (day[d] - base) * 24 + hour[hms] - 1
    if len(pos) and (pos.min() < 0 or pos.max() >= n):
        raise ValueError("ファイル名の年の範囲の外の時刻があります")
    num, flag, direction = Memo(_tenths), Memo(_flag), Memo(_direction)
    out = {}
    for eid, c in found.items():
        conv = direction if eid == TEXT else num
        m = len(times)
        v = np.fromiter(map(conv.__getitem__, c["v"]), np.int16, m) if "v" in c else np.full(m, FILL, np.int16)
        q, h = (np.fromiter(map(flag.__getitem__, c[k]), np.int16, m) if k in c else np.full(m, -1, np.int16)
                for k in ("q", "h"))
        out[eid] = (pos, v, q, h)
    return out, unknown


def read_npz(path: Path, base: int, n: int) -> tuple[dict, list[str]]:
    y0, y1 = span_of(path)
    offset = (date(y0, 1, 1).toordinal() - base) * 24
    hours = (date(y1 + 1, 1, 1).toordinal() - date(y0, 1, 1).toordinal()) * 24
    with np.load(path) as d:
        v, q, h = d["temp"], d["quality"], d["homog"]
    if not len(v) == len(q) == len(h) == hours:
        raise ValueError(f"長さが違います（{len(v)} / {hours}）")
    return {"temp": (np.arange(offset, offset + hours), v, q, h)}, []


def span_of(path: Path) -> tuple[int, int]:
    a, z = path.name.split(".")[0].split("-")
    return int(a), int(z)


def find_inputs(data: Path) -> dict[int, list[Path]]:
    """地点ごとの入力。後ろのものほど優先する（npz が先、obsdl が後）。"""
    out: dict[int, list[Path]] = {}
    for pattern in ("hourly_obs/*/*-*.npz", "obsdl/*-hour/*/*-*.csv.gz"):
        for p in sorted(data.glob(pattern)):
            # 取っている途中の一時ファイル（x.tmp.npz など）は拾わない
            a, _, z = p.name.split(".")[0].partition("-")
            if p.parent.name.isdigit() and a.isdigit() and z.isdigit() and ".tmp" not in p.name:
                out.setdefault(int(p.parent.name), []).append(p)
    return out


# ---------------------------------------------------------------- 書く

def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_if_changed(path: Path, data: bytes) -> bool:
    try:
        if path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    write_atomic(path, data)
    return True


@lru_cache(maxsize=None)
def year_times(y: int) -> list[str]:
    start = np.datetime64(f"{y}-01-01T01", "h")
    stop = np.datetime64(f"{y + 1}-01-01T01", "h")
    return [f"{t}:00" for t in np.datetime_as_string(np.arange(start, stop)).tolist()]


NUM = Memo(lambda v: "" if v == FILL else f"{v / 10:.1f}")
DIR = Memo(lambda v: "" if v == FILL else DIRECTIONS[v])
FLAG = Memo(lambda v: str(v) if v > 0 else "")


def year_csv(y: int, code: int, name: str, arrays: dict, lo: int, hi: int) -> bytes:
    empty = repeat("")
    values, quals = [], []
    homog = empty
    for eid in IDS:
        if eid not in arrays:
            values.append(empty)
            quals.append(empty)
            continue
        v, q, h = (a[lo:hi] for a in arrays[eid])
        values.append(map((DIR if eid == TEXT else NUM).__getitem__, v.tolist()))
        quals.append(map(FLAG.__getitem__, q.tolist()))
        if eid == "temp":
            homog = map(FLAG.__getitem__, np.where(v != FILL, h, -1).tolist())
    rows = zip(year_times(y), repeat(str(code)), repeat(name), *values, *quals, homog)
    text = ",".join(COLUMNS) + "\n" + "\n".join(map(",".join, rows)) + "\n"
    return gzip.compress(text.encode("utf-8"), compresslevel=6, mtime=0)


def ranges(years: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for y in years:
        if out and y == out[-1][1] + 1:
            out[-1][1] = y
        else:
            out.append([y, y])
    return out


def read_station(paths: list[Path]) -> tuple[int, int, dict[str, tuple], set[str]]:
    """1 地点の入力を読んで、1 時間ごとの配列にする（export_hourly_files.py も使う）。

    戻り値は（最初の年, 最後の年, {項目: (値, 品質, 均質)}, 知らない項目の見出し）。
    配列の先頭は最初の年の 1 月 1 日 01:00。値は ×10 の整数（風向は DIRECTIONS の番号）。
    """
    spans = [span_of(p) for p in paths]
    y0, y1 = min(a for a, _ in spans), max(z for _, z in spans)
    base = date(y0, 1, 1).toordinal()
    n = (date(y1 + 1, 1, 1).toordinal() - base) * 24
    arrays: dict[str, tuple] = {}
    unknown: set[str] = set()
    for p in paths:
        try:
            got, unk = (read_npz if p.suffix == ".npz" else read_obsdl)(p, base, n)
        except Exception as e:
            raise ValueError(f"{p}: {e}") from e
        unknown.update(unk)
        for eid, (pos, v, q, h) in got.items():
            if eid not in arrays:
                arrays[eid] = (np.full(n, FILL, np.int16), np.full(n, -1, np.int16), np.full(n, -1, np.int16))
            take = (v != FILL) | (q > 0)        # 何も言っていない時刻は、前の入力を残す
            for dst, src in zip(arrays[eid], (v, q, h)):
                dst[pos[take]] = src[take]
    return y0, y1, arrays, unknown


def build_station(code: int, name: str, paths: list[Path], out: Path) -> dict:
    """1 地点を読んで、年ごとのファイルを書く（子プロセスで動く）。"""
    y0, y1, arrays, unknown = read_station(paths)
    base = date(y0, 1, 1).toordinal()

    folder = out / str(code)
    have: dict[str, list[int]] = {}
    made: list[int] = []
    written = 0
    for y in range(y0, y1 + 1):
        lo = (date(y, 1, 1).toordinal() - base) * 24
        hi = (date(y + 1, 1, 1).toordinal() - base) * 24
        present = [eid for eid in arrays if (arrays[eid][0][lo:hi] != FILL).any()]
        if not present:
            continue
        for eid in present:
            have.setdefault(eid, []).append(y)
        folder.mkdir(parents=True, exist_ok=True)
        written += write_if_changed(folder / f"{y}.csv.gz", year_csv(y, code, name, arrays, lo, hi))
        made.append(y)
    remove_years(folder, keep=set(made))
    return {"years": {e: ranges(have[e]) for e in IDS if e in have}, "files": made,
            "written": written, "unknown": sorted(unknown)}


def remove_years(folder: Path, keep: set[int]) -> None:
    """入力から値が無くなった年のファイルを消す（index.json に無いファイルを残さない）。"""
    if not folder.is_dir():
        return
    for p in folder.glob("*.csv.gz"):
        y = p.name.removesuffix(".csv.gz")
        if y.isdigit() and int(y) not in keep:
            p.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()


def log(msg: str) -> None:
    print(msg, flush=True)


def lock_out(out: Path):
    """出力の場所のロック。取れなければ None（ほかの書き出しが動いている）。"""
    lock = open(out.with_name(f".{out.name}.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def station_list(data: Path, given: Path | None) -> list[dict]:
    """公開している stations.json の地点。fetch_obsdl が取った控えがあれば、通信しない。"""
    path = given or data / "obsdl" / "_stations.json"
    if given or path.is_file():
        st = json.loads(path.read_text(encoding="utf-8"))["stations"]
    else:
        import fetch_obsdl
        st = fetch_obsdl.stations()
    return st


def station_names(data: Path, given: Path | None) -> dict[int, str]:
    return {int(s["code"]): s["name"] for s in station_list(data, given)}


def export(data: Path, out: Path, names: dict[int, str], jobs: int) -> int:
    """作る。戻り値は、失敗した地点の数。"""
    started = time.monotonic()
    inputs = find_inputs(data)
    if not inputs:
        # 場所の指定を間違えたときに、作ってあるものを空にしないため
        log(f"時別の入力がありません（{data}）。何も変えません")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    lock = lock_out(out)
    if lock is None:
        log("ほかの export_hourly が動いています。二重には動かしません")
        return 1
    for tmp in out.glob("**/.*.tmp"):          # 前に途中で止められた残り
        tmp.unlink()

    state_path = out.with_name(f".{out.name}.state.json")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        old = state["stations"] if state["format"] == FORMAT else {}
    except (OSError, ValueError, KeyError):
        old = {}
    done: dict[str, dict] = {}
    todo: list[tuple[int, str, list[Path], list]] = []
    failed = 0
    for code in sorted(inputs):
        prev = old.get(str(code))
        if code not in names:
            log(f"  地点 {code} が stations.json にありません。飛ばします")
            failed += 1
            if prev:
                done[str(code)] = prev
            continue
        stats = [(p, p.stat()) for p in inputs[code]]
        sig = [names[code], *([p.relative_to(data).as_posix(), s.st_size, s.st_mtime_ns] for p, s in stats)]
        if prev and prev["sig"] == sig and all((out / str(code) / f"{y}.csv.gz").is_file() for y in prev["files"]):
            done[str(code)] = prev
        else:
            todo.append((code, names[code], inputs[code], sig))
    log(f"地点 {len(inputs):,}（作り直す {len(todo):,}・変わらない {len(done):,}）、{jobs} 並列")

    def save() -> None:
        write_atomic(state_path, json.dumps({"format": FORMAT, "stations": {**old, **done}},
                                            sort_keys=True).encode("utf-8"))

    written = n = 0
    unknown: set[str] = set()
    saved = reported = time.monotonic()
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(build_station, code, name, paths, out): (code, sig)
                   for code, name, paths, sig in todo}
        for f in as_completed(futures):
            code, sig = futures[f]
            n += 1
            try:
                r = f.result()
            except Exception as e:            # 1 地点の壊れた入力で、ほかの地点を止めない
                log(f"  失敗 {code}: {e}")
                failed += 1
                if str(code) in old:          # 前に作ったものは残す
                    done[str(code)] = old[str(code)]
                continue
            written += r["written"]
            unknown.update(r["unknown"])
            done[str(code)] = {"sig": sig, "years": r["years"], "files": r["files"]}
            now = time.monotonic()
            if now - reported >= 5 or n == len(todo):
                log(f"  {n:,}/{len(todo):,} 地点・書いたもの {written:,} 本（{now - started:.0f} 秒）")
                reported = now
            if now - saved >= SAVE_EVERY:
                save()
                saved = now

    for gone in set(old) - {str(c) for c in inputs}:
        remove_years(out / gone, keep=set())
    old = {}                                  # これ以降の控えは、今ある地点だけ
    save()

    index = {"generated_from": "気象庁の時別値（過去の気象データ・ダウンロード）",
             "attribution": ATTRIBUTION, "license": LICENSE, "columns": column_docs(),
             # 項目の順は IDS にそろえる（控えから読んだものはキーが並べ替わっていて、バイト列が変わる）
             "stations": {c: {e: done[c]["years"][e] for e in IDS if e in done[c]["years"]}
                          for c in sorted(done, key=int) if done[c]["files"]}}
    write_if_changed(out / "README.txt", readme().encode("utf-8-sig"))   # BOM はブラウザの文字化けを防ぐ
    write_if_changed(out / "index.json",
                     json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    if unknown:
        log(f"知らない項目は出していません: {'、'.join(sorted(unknown))}（ELEMENTS に足してください）")
    files = sum(len(v["files"]) for v in done.values())
    log(f"終了: {len(index['stations']):,} 地点・{files:,} 本（書いたもの {written:,}）・失敗 {failed}・"
        f"{time.monotonic() - started:.0f} 秒")
    return failed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="時別値から、R2 に置く CSV を作る")
    ap.add_argument("--data", type=Path, default=BASE / "data")
    ap.add_argument("--out", type=Path, default=BASE / "dist" / "hourly")
    ap.add_argument("--stations", type=Path, help="stations.json（既定は data/obsdl/ の控え、無ければ取る）")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    args = ap.parse_args(argv)
    data, out = args.data.resolve(), args.out.resolve()
    return 1 if export(data, out, station_names(data, args.stations), max(1, args.jobs)) else 0


if __name__ == "__main__":
    sys.exit(main())
