#!/usr/bin/env python3
"""気象庁の「過去の気象データ・ダウンロード」から、手元に無い観測値を夜のあいだに少しずつ取る。

取った CSV は**届いたまま** data/obsdl/ に残す。読み方を直しても、気象庁へ取り直しに行かなくて済む。
計画と量の見積もりは docs/plans/jma-three-pages.md。

仕事（この順に進む）
    precip-day  雨だけを測る地点の日降水量（1976 年〜）。蓄積を始めた 2026-08-20 より前が無い
    sun-day     日照時間の日別（官署は 1961 年〜、アメダスは 1976 年〜）。同じく無い
    temp-hour   気温の時別値のうち、1991〜2020 年（data/hourly_obs/、deb2 で取得済み）の前と後

    2026 年の時別は、年が明けてから 1 年分をまとめて取る（年の途中の期間は後で取り直しになる）。

気象庁への配慮
    気象庁へは Cloudflare の Worker（amedas-point の POST /obsdl）から行く。一度に 1 回だけ取り、
    取るのにかかった時間以上（最低 15 秒）待ってから次を取る。--window の時間帯だけ動く。
    失敗したら 5 分から倍々に待ち、続けて 6 回失敗したら、その夜はやめて次の窓を待つ。
    一度取れたものは二度と取らない。

使い方
    python fetch_obsdl.py plan
    python fetch_obsdl.py fetch --window 23:00-06:00 [--jobs temp-hour] [--limit 3]
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import json
import signal
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from build_hourly_normals import (Stop, _on_signal, in_window, log, parse_window,
                                  seconds_until_open, sleep_interruptible)
from weatherlib import etrn_worker, jma

BASE = Path(__file__).resolve().parent
OUT = BASE / "data" / "obsdl"
STATIONS_URL = "https://weather.time-j.net/data/daily/stations.json"
YEAR_URL = "https://weather.time-j.net/data/daily/years/2026.nc"
STATIONS = OUT / "_stations.json"
JST = timezone(timedelta(hours=9))
USER_AGENT = jma.USER_AGENT + " fetch_obsdl"
MIN_INTERVAL = 15.0
NIGHT_FAILS = 6                 # 続けてこれだけ失敗したら、その夜はやめる
MAX_ATTEMPTS = 3                # 同じ依頼を試す回数（夜をまたいで数える）
RAIN_ONLY_FIRST = "2026-08-20"  # 蓄積を始めた日。ここから始まる地点は、それより前を持っていない
DAY_END = "2026-11-30"          # 日別を取る終わり。蓄積と重ねて、値が合うかも確かめられるようにする
AMEDAS_CHUNKS = [(1973, 1978), (1979, 1984), (1985, 1990), (2021, 2025)]
KANSHO_CHUNKS = [(1961, 1966), (1967, 1972), *AMEDAS_CHUNKS]


def stations() -> list[dict]:
    """公開している地点の一覧。どの機械でも同じ一覧で動くよう、サイトから 1 度だけ取って使い続ける。"""
    if not STATIONS.is_file():
        OUT.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(STATIONS_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as res:
            body = res.read()
        json.loads(body)
        STATIONS.write_bytes(body)
    return json.loads(STATIONS.read_text(encoding="utf-8"))["stations"]


def sun_codes() -> set[int]:
    """いま日照を測っている地点。測っていない地点に頼むと、気象庁は CSV ではなく案内のページを返す。"""
    p = OUT / "_2026.nc"
    if not p.is_file():
        req = urllib.request.Request(YEAR_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as res:
            p.write_bytes(res.read())
    import netCDF4
    import numpy as np
    with netCDF4.Dataset(p) as ds:
        have = ~np.ma.getmaskarray(ds["sun"][:, :])
        return {int(c) for c, ok in zip(ds["station_code"][:], have.any(axis=1)) if ok}


def stid(code: int) -> str:
    return f"s{code}" if code > 9999 else f"a{code:04d}"


def jobs(only: set[str] | None = None) -> list[dict]:
    """依頼の一覧。key は保存先の名前（data/obsdl/ の下）。"""
    st = [s for s in stations() if s["active"]]
    st.sort(key=lambda s: (s["code"] <= 9999, s["code"]))        # 官署を先に
    rain_only = {s["code"] for s in st if s["first"] == RAIN_ONLY_FIRST}
    out = []
    for s in st:
        if s["code"] in rain_only:
            out.append({"job": "precip-day", "s": s, "from": "1976-01-01", "to": DAY_END,
                        "body": {"kind": "obs", "unit": "day", "elements": ["101"]}})
    sun = sun_codes()
    for s in st:
        if s["code"] in sun:
            out.append({"job": "sun-day", "s": s, "from": "1961-01-01" if s["code"] > 9999 else "1976-01-01",
                        "to": DAY_END, "body": {"kind": "obs", "unit": "day", "elements": ["401"]}})
    for s in st:
        if s["code"] in rain_only:
            continue
        for a, z in KANSHO_CHUNKS if s["code"] > 9999 else AMEDAS_CHUNKS:
            if z >= int(s["first"][:4]):
                out.append({"job": "temp-hour", "s": s, "from": f"{a}-01-01", "to": f"{z}-12-31",
                            "body": {"kind": "hourly"}, "years": (a, z)})
    for j in out:
        j["key"] = f"{j['job']}/{j['s']['code']}/{j['from'][:4]}-{j['to'][:4]}"
    return [j for j in out if not only or j["job"] in only]


def path_of(key: str) -> Path:
    return OUT / f"{key}.csv.gz"


def request_body(j: dict) -> dict:
    b = {**j["body"], "stid": stid(j["s"]["code"])}
    if "years" in j:                       # 前からある中継の形（年の範囲、気温だけ）
        b["from"], b["to"] = j["years"]
    else:
        b["from"], b["to"] = j["from"], j["to"]
    return b


def check(j: dict, body: bytes | None) -> str | None:
    """届いた CSV が、頼んだものか。だめなら理由。

    混んでいるときなどに、気象庁は 200 で HTML の案内を返す。保存すると取れたことになってしまう。"""
    if not body:
        return "本文が無い"
    try:
        text = body.decode("cp932")
    except UnicodeDecodeError:
        return "CSV ではない（文字コード）"
    if not text.startswith("ダウンロードした時刻"):
        return "CSV ではない"
    rows = sum(1 for ln in text.splitlines() if ln[:1].isdigit() and "/" in ln[:8])
    days = (date.fromisoformat(j["to"]) - date.fromisoformat(j["from"])).days + 1
    want = days * (24 if j["job"].endswith("-hour") else 1)
    return None if rows == want else f"行数が違う（{rows:,} / {want:,}）"


def ledger(entry: dict) -> None:
    with (OUT / "_ledger.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now(JST).isoformat(timespec="seconds"), **entry},
                           ensure_ascii=False) + "\n")


def failures() -> dict[str, int]:
    p, n = OUT / "_ledger.jsonl", {}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if not e["ok"]:
                n[e["key"]] = n.get(e["key"], 0) + 1
    return n


def cmd_plan(args) -> int:
    all_ = jobs(args.jobs)
    for name in dict.fromkeys(j["job"] for j in all_):
        js = [j for j in all_ if j["job"] == name]
        left = sum(not path_of(j["key"]).is_file() for j in js)
        log(f"{name}: {len(js):,} 回 / 残り {left:,} 回")
    return 0


def wait_for_window(win) -> None:
    while win and not Stop.flag and not in_window(win, datetime.now(JST)):
        wait = seconds_until_open(win, datetime.now(JST))
        log(f"窓の外です。{wait / 3600:.1f} 時間後に再開します")
        sleep_interruptible(wait + 5)


def cmd_fetch(args) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    lock = open(OUT / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("ほかの fetch_obsdl が動いています。二重には動かしません")
        return 1
    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)
    base, token = etrn_worker.load_env()
    win, interval = parse_window(args.window), max(args.interval, MIN_INTERVAL)
    fails = failures()
    todo = [j for j in jobs(args.jobs)
            if not path_of(j["key"]).is_file() and fails.get(j["key"], 0) < MAX_ATTEMPTS]
    log(f"開始: 残り {len(todo):,} 回（Worker 経由、間隔 {interval:.0f} 秒以上、窓 {args.window or 'なし'}）")
    n_ok = n_ng = streak = 0
    old_worker = False                   # Worker がまだ obs（日別）を知らない
    later: list[dict] = []
    while todo or later:
        if not todo:
            if not old_worker or args.limit:
                break
            # 日別だけが残った。次の夜にもう一度きく（そのあいだに Worker が上がるのを待つ）
            log(f"Worker が日別に対応していないので、{len(later):,} 回を次の窓へ回します")
            sleep_interruptible(8 * 3600)
            todo, later, old_worker = later, [], False
        wait_for_window(win)
        if Stop.flag or (args.limit and n_ok + n_ng >= args.limit):
            break
        j = todo.pop(0)
        if old_worker and j["body"]["kind"] == "obs":
            later.append(j)
            continue
        t0 = time.monotonic()
        status, body = etrn_worker.obsdl(request_body(j), base, token, user_agent=USER_AGENT)
        took = time.monotonic() - t0
        if status == 400 and j["body"]["kind"] == "obs":
            log("Worker がまだ日別（kind: obs）を知りません。先に時別の気温を取ります（deploy_worker.py --apply で上がります）")
            old_worker = True
            later.append(j)
            continue
        why = f"HTTP {status}" if status != 200 else check(j, body)
        if why:
            n_ng, streak = n_ng + 1, streak + 1
            ledger({"key": j["key"], "ok": False, "why": why, "seconds": round(took, 1)})
            if streak >= NIGHT_FAILS:
                log(f"  続けて {streak} 回失敗しました（{why}）。今夜はやめて、次の窓を待ちます")
                sleep_interruptible(8 * 3600)
                streak = 0
            else:
                wait = min(300.0 * 2 ** (streak - 1), 3600.0)
                log(f"  失敗 {j['s']['name']}（{j['key']}）{why}。{wait / 60:.0f} 分待ちます")
                sleep_interruptible(wait)
            continue
        streak = 0
        p = path_of(j["key"])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(body, 6, mtime=0))
        tmp.replace(p)
        n_ok += 1
        ledger({"key": j["key"], "ok": True, "seconds": round(took, 1), "bytes": len(body)})
        if n_ok % 20 == 0 or n_ok <= 3:
            log(f"  {n_ok:,} 済・残り {len(todo) + len(later):,}  {j['s']['name']}（{j['key']}）{took:.0f} 秒")
        sleep_interruptible(max(interval, took))
    log(f"終了: 成功 {n_ok:,}・失敗 {n_ng:,}（残りは同じコマンドで続きから）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["plan", "fetch"])
    ap.add_argument("--jobs", type=lambda s: set(s.split(",")), help="precip-day,sun-day,temp-hour（既定は全部）")
    ap.add_argument("--window", help="動いてよい時間帯（JST）HH:MM-HH:MM")
    ap.add_argument("--interval", type=float, default=MIN_INTERVAL, help="次の依頼までの最低の秒数（15 以上）")
    ap.add_argument("--limit", type=int, default=0, help="今回の依頼の数の上限（試し用）")
    args = ap.parse_args()
    return {"plan": cmd_plan, "fetch": cmd_fetch}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
