#!/usr/bin/env python3
"""世界の天気の取得ドライバ。worldtime-web(time-j.net)向けの /data/world/ を生成する。

出力(毎回上書き。増えない。パスは全部小文字):
    data/world/forecast/{place}.json … met.no 予報(日本以外の515都市、hourly 48h + daily 8日)
    data/world/metar/{icao}.json     … METAR 実測(通報の無い局は前回値を残す)
    data/world/index.json            … ファイルがある物の一覧と更新時刻
    data/world_state.json            … 都市ごとの控え(Last-Modified など。公開しない)

public/ には触らない。public/data/world/ へは generate.py が写す。

都市マスター: master/world_cities.json(worldtime-web 側で生成)

毎時動かす。METAR は毎回全局。予報は、最後に確かめてから 5 時間以上たった都市を
古い順に 1 回 110 都市まで(まだ取っていない都市は上限の外)。met.no の Expires の前は
聞かず、If-Modified-Since を付けて、304 なら中身はそのまま。
失敗した都市と局は前の値を残す。全部失敗したときだけ終了コード 1。

usage:
    .venv/bin/python fetch_world.py                 # METAR + 予報
    .venv/bin/python fetch_world.py --metar-only
    .venv/bin/python fetch_world.py --forecast-only
    .venv/bin/python fetch_world.py --limit 3       # 動作確認用
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from weatherlib import world
from weatherlib.storelock import store_lock

BASE = Path(__file__).resolve().parent
MASTER = BASE / "master"
WORLD = BASE / "data" / "world"
STATE = BASE / "data" / "world_state.json"
LOCK = BASE / "data" / "world.lock"

REFRESH = timedelta(hours=5)    # 最後に確かめてから、次に聞くまで
PER_RUN = 110                   # 1 回で聞く都市の上限(まだ取っていない都市は数えない)
MAX_FAILURES = 5                # 続けてこれだけ失敗したら、その回の予報はやめる


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def stamp(t: datetime) -> str:
    return t.isoformat(timespec="seconds").replace("+00:00", "Z")


def log(message: str) -> None:
    print(message, flush=True)


def read_json(path: Path) -> dict:
    """前の控えや一覧を読む。無いか壊れていれば空から。"""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def load_cities() -> list[dict]:
    """都市マスター。読めないか空なら、何も消さないうちに止まる。"""
    path = MASTER / "world_cities.json"
    try:
        cities = json.loads(path.read_text(encoding="utf-8"))["cities"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SystemExit(f"{path} を読めません: {e!r}")
    if not cities:
        raise SystemExit(f"{path} に都市がありません")
    return cities


def forecast_rel(city: dict) -> str:
    return f'forecast/{city["place"]}.json'.lower()


def metar_rel(icao: str) -> str:
    return f"metar/{icao}.json".lower()


def prune(cities: list[dict], state: dict) -> None:
    """都市マスターから無くなった都市と局のファイルと控えを消す。"""
    keep = {forecast_rel(c) for c in cities if c["forecast"]}
    keep |= {metar_rel(c["icao"]) for c in cities if c["icao"]}
    keep.add("index.json")
    if WORLD.is_dir():
        removed = world.remove_except(WORLD, keep)
        if removed:
            log(f"  都市マスターに無いファイルを {removed} 件消しました")
    places = {c["place"] for c in cities if c["forecast"]}
    gone = [p for p in state if p not in places]
    for place in gone:
        del state[place]
    if gone:
        world.write_json(STATE, state)


def write_index(cities: list[dict], updated: dict) -> None:
    """ファイルがある物を全部並べる。updated はこの回に取れた種類の時刻だけ。"""
    index = read_json(WORLD / "index.json")
    index["forecast"] = [c["place"] for c in cities
                         if c["forecast"] and (WORLD / forecast_rel(c)).is_file()]
    index["metar"] = sorted({c["icao"] for c in cities
                             if c["icao"] and (WORLD / metar_rel(c["icao"])).is_file()})
    index.update(updated)
    world.write_json(WORLD / "index.json", index)


def fetch_metar_files(cities: list[dict], fetched: str, limit: int) -> tuple[int, int]:
    """METAR を取って書く。(取れた局, 聞いた局) を返す。"""
    icaos = sorted({c["icao"] for c in cities if c["icao"]})
    if limit:
        icaos = icaos[:limit]
    obs, errors = world.fetch_metars(icaos)
    for icao, o in obs.items():
        o["fetched"] = fetched
        world.write_json(WORLD / metar_rel(icao), o)
    for e in errors:
        log(f"  METAR の取得に失敗: {e}")
    return len(obs), len(icaos)


def select(cities: list[dict], state: dict, now: datetime) -> list[dict]:
    """この回に聞く都市を、前に聞いたのが古い順に返す。

    まだファイルが無い都市は全部。ある都市は、確かめてから REFRESH 以上たったものを
    PER_RUN まで。どちらも Expires の前は聞かない。
    失敗した都市も「聞いた時刻」で後ろへ回る(いつも失敗する都市が先頭に居座ると、
    続けて失敗したところで打ち切って、ほかの都市が取れなくなる)。
    """
    due = []
    for city in cities:
        s = state.get(city["place"], {})
        if s.get("url") != world.metno_url(city["lat"], city["lng"]):
            s = {}      # 緯度経度が変わったら、前の控えは使わない
        if s.get("expires") and datetime.fromisoformat(s["expires"]) > now:
            continue
        have = (WORLD / forecast_rel(city)).is_file()
        checked = s.get("checked")
        if have and checked and now - datetime.fromisoformat(checked) < REFRESH:
            continue
        due.append((s.get("tried", ""), have, city))
    due.sort(key=lambda x: x[0])

    targets, counted = [], 0
    for _, have, city in due:
        if have:
            if counted >= PER_RUN:
                continue
            counted += 1
        targets.append(city)
    return targets


def fetch_city(city: dict, state: dict, fetched: str, checked: str) -> str:
    """1 都市を聞く。"new"(書き直した)か "same"(304)を返す。"""
    place = city["place"]
    path = WORLD / forecast_rel(city)
    url = world.metno_url(city["lat"], city["lng"])
    old = state.get(place, {})
    if old.get("url") != url:
        old = {}
    entry = state[place] = {**old, "url": url, "tried": checked}

    since = old.get("last_modified") if path.is_file() else None
    status, headers, body = world.http_get(
        url, headers={"If-Modified-Since": since} if since else None)
    entry.pop("expires", None)
    if headers.get("Expires"):
        try:
            entry["expires"] = stamp(parsedate_to_datetime(headers["Expires"])
                                     .astimezone(timezone.utc))
        except (TypeError, ValueError):
            pass

    if status == 304:
        if not path.is_file():
            raise ValueError("ファイルが無いのに 304 が返った")
        result = "same"
    else:
        world.write_json(path, world.transform_forecast(json.loads(body), city, fetched))
        entry.pop("last_modified", None)
        if headers.get("Last-Modified"):
            entry["last_modified"] = headers["Last-Modified"]
        result = "new"
    entry["checked"] = checked
    return result


def fetch_forecast_files(cities: list[dict], state: dict, fetched: str,
                         checked: str, limit: int) -> dict:
    """予報を取って書く。{"new": n, "same": n, "failed": n} を返す。"""
    targets = [c for c in cities if c["forecast"]]
    if limit:
        targets = targets[:limit]
    targets = select(targets, state, now_utc())
    count = {"new": 0, "same": 0, "failed": 0}
    in_a_row = 0
    for n, city in enumerate(targets, 1):
        try:
            count[fetch_city(city, state, fetched, checked)] += 1
            in_a_row = 0
        except Exception as e:
            count["failed"] += 1
            in_a_row += 1
            log(f'  予報の取得に失敗 {city["place"]}: {e!r}')
            if getattr(e, "code", None) in world.BLOCKED:
                log("  met.no に断られたので、この回の予報はやめます")
                break
        # 途中で止められても、取れた分の控えが残るように毎回書く
        world.write_json(STATE, state)
        if in_a_row >= MAX_FAILURES:
            log(f"  続けて {MAX_FAILURES} 都市失敗したので、この回の予報はやめます")
            break
        if n % 100 == 0:
            log(f"  予報 {n}/{len(targets)}")
        time.sleep(world.REQUEST_INTERVAL)
    return count


def run(args: argparse.Namespace) -> int:
    started = time.monotonic()
    now = now_utc()
    fetched = stamp(now)
    # 確かめた時刻は分で切り捨てる。秒のずれで「まだ 5 時間たたない」となり、
    # 毎時の回を 1 つ逃して 6 時間おきになるのを防ぐ
    checked = stamp(now.replace(second=0, microsecond=0))

    cities = load_cities()
    state = read_json(STATE)
    prune(cities, state)

    parts, tried, got = [], 0, 0
    # METAR が先。片方が失敗しても、もう片方は進める
    if not args.forecast_only:
        try:
            n, asked = fetch_metar_files(cities, fetched, args.limit)
            parts.append(f"METAR {n}/{asked} 局")
            tried += 1
            got += n > 0
            write_index(cities, {"metar_updated": fetched} if n else {})
        except Exception as e:
            log(f"  METAR を書けませんでした: {e!r}")
            parts.append("METAR 失敗")
            tried += 1
    if not args.metar_only:
        try:
            c = fetch_forecast_files(cities, state, fetched, checked, args.limit)
            parts.append(f'予報 新しい {c["new"]}・変わらない {c["same"]}・失敗 {c["failed"]}')
            ok = c["new"] + c["same"]
            tried += bool(ok + c["failed"])
            got += ok > 0
            write_index(cities, {"forecast_updated": fetched} if ok else {})
            world.write_json(STATE, state)
        except Exception as e:
            log(f"  予報を書けませんでした: {e!r}")
            parts.append("予報 失敗")
            tried += 1

    log(f'{fetched} 世界の天気: {"、".join(parts)}、{time.monotonic() - started:.0f} 秒')
    return 1 if tried and not got else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="世界の天気を data/world/ に取る")
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--forecast-only", action="store_true")
    which.add_argument("--metar-only", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="対象件数を制限(動作確認用)")
    args = ap.parse_args(argv)

    lock = store_lock(0, path=LOCK)
    try:
        lock.__enter__()
    except TimeoutError:
        log("世界の天気: 前の回がまだ動いているので、何もしません")
        return 0
    try:
        return run(args)
    finally:
        lock.__exit__(None, None, None)


if __name__ == "__main__":
    raise SystemExit(main())
