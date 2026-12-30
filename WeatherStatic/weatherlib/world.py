"""世界の天気(worldtime-web 向け /data/world/ 配信)の取得・変換。

ソース:
    met.no locationforecast/2.0 compact … 都市別予報(CC BY 4.0、UA 識別必須)
    aviationweather.gov data API        … METAR 実測(米国政府、認証不要)

すべて標準ライブラリのみ。都市マスターは master/world_cities.json
(worldtime-web の tools/export_world_cities.py が生成)。
ファイルを data/world/ から public/ へ写す sync_world() もここ(generate.py が呼ぶ)。
"""
from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

USER_AGENT = "WeatherStaticWorld/0.1 (https://www.time-j.net; contact: saki@yniji.net)"
METNO_URL = "https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}"
AWC_METAR_URL = "https://aviationweather.gov/api/data/metar?ids={ids}&format=json"
REQUEST_INTERVAL = 0.3  # 秒。met.no への連続リクエスト間隔
FORECAST_DAYS = 8
HOURLY_HOURS = 48
TIMEOUT = 30
RETRY_WAIT = 2
# 「もう聞かないで」の応答。取り直さず、その回の残りもやめる
BLOCKED = (403, 429)


def http_get(url: str, *, headers: dict | None = None, retry: int = 0):
    """(状態コード, 応答ヘッダ, 本文) を返す。304 は例外にしない。"""
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **(headers or {})})
    for attempt in range(retry + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
                body = res.read()
                if res.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return res.status, res.headers, body
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return 304, e.headers, b""
            if e.code in BLOCKED or attempt >= retry:
                raise
        except Exception:
            if attempt >= retry:
                raise
        time.sleep(RETRY_WAIT)
    raise RuntimeError("unreachable")


# ---------------------------------------------------------------- ファイル

def write_if_changed(path: Path, data: bytes) -> bool:
    """中身が変わるときだけ、別の名前に書いてから名前を替える。書いたら True。"""
    try:
        if path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def write_json(path: Path, obj: dict) -> bool:
    return write_if_changed(
        path, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def remove_except(root: Path, keep: set[str]) -> int:
    """root の下の、keep(root からの相対パス)に無いファイルと、空になったフォルダを消す。"""
    n = 0
    for p in sorted(root.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if p.is_dir() and not p.is_symlink():
            if not any(p.iterdir()):
                p.rmdir()
        elif p.relative_to(root).as_posix() not in keep:
            p.unlink(missing_ok=True)
            n += 1
    return n


def sync_world(src: Path, dst: Path) -> tuple[int, int, int] | None:
    """data/world/ を public/data/world/ へ写す。(全部, 書いた, 消した) の数を返す。

    src が無ければ何もしない。取得と同時に動いてもよい(取得の側も名前の付け替えで書く)。
    """
    if not src.is_dir():
        return None
    # index.json は最後に写す(一覧にあるのにファイルが無い状態を作らない)
    files = sorted((p.relative_to(src).as_posix() for p in src.rglob("*.json")
                    if not p.name.startswith(".")),
                   key=lambda r: (r == "index.json", r))
    keep, written = set(), 0
    for rel in files:
        try:
            data = (src / rel).read_bytes()
        except FileNotFoundError:   # 一覧を作ったあとで取得の側が消した
            continue
        written += write_if_changed(dst / rel, data)
        keep.add(rel)
    removed = remove_except(dst, keep) if dst.is_dir() else 0
    return len(keep), written, removed


# ---------------------------------------------------------------- met.no 予報

def metno_url(lat: float, lon: float) -> str:
    return METNO_URL.format(lat=round(lat, 4), lon=round(lon, 4))


def _symbol(data: dict) -> str:
    for key in ("next_1_hours", "next_6_hours", "next_12_hours"):
        s = data.get(key, {}).get("summary", {}).get("symbol_code")
        if s:
            return s
    return ""


def transform_forecast(raw: dict, city: dict, fetched: str) -> dict:
    """met.no compact JSON → 配信スキーマ(ソース中立)に変換する。

    hourly: 直近48時間(1時間または6時間刻み、APIの粒度のまま)
    daily : 現地日付で集計した8日分(気温min/max・降水量・正午前後の天気)
    """
    tz = ZoneInfo(city["tz"])
    series = raw["properties"]["timeseries"]
    t0 = datetime.fromisoformat(series[0]["time"])

    hourly = []
    days: dict[str, dict] = {}
    for entry in series:
        t = datetime.fromisoformat(entry["time"])
        data = entry["data"]
        inst = data.get("instant", {}).get("details", {})
        temp = inst.get("air_temperature")
        local = t.astimezone(tz)

        if (t - t0).total_seconds() <= HOURLY_HOURS * 3600:
            hourly.append({
                "t": t.isoformat().replace("+00:00", "Z"),
                "temp": temp,
                "sym": _symbol(data),
                "pre": (data.get("next_1_hours") or data.get("next_6_hours", {}))
                    .get("details", {}).get("precipitation_amount"),
                "wind": inst.get("wind_speed"),
                "wdir": inst.get("wind_from_direction"),
                "rh": inst.get("relative_humidity"),
            })

        d = days.setdefault(local.date().isoformat(), {
            "temps": [], "pre": 0.0, "sym": "", "sym_dist": 99})
        if temp is not None:
            d["temps"].append(temp)
        if "next_1_hours" in data:
            d["pre"] += data["next_1_hours"].get("details", {}) \
                .get("precipitation_amount") or 0.0
        elif "next_6_hours" in data:
            d["pre"] += data["next_6_hours"].get("details", {}) \
                .get("precipitation_amount") or 0.0
        # 現地正午に最も近い時点の天気を日代表にする
        dist = abs(local.hour - 12)
        sym = data.get("next_6_hours", {}).get("summary", {}).get("symbol_code") \
            or _symbol(data)
        if sym and dist < d["sym_dist"]:
            d["sym"], d["sym_dist"] = sym, dist

    daily = []
    for date_str in sorted(days)[:FORECAST_DAYS]:
        d = days[date_str]
        if not d["temps"]:
            continue
        daily.append({
            "date": date_str,
            "tmin": round(min(d["temps"]), 1),
            "tmax": round(max(d["temps"]), 1),
            "pre": round(d["pre"], 1),
            "sym": d["sym"],
        })

    return {
        "place": city["place"],
        "name": city["name"],
        "updated": raw["properties"]["meta"]["updated_at"],
        "fetched": fetched,
        "source": "MET Norway (CC BY 4.0)",
        "hourly": hourly,
        "daily": daily,
    }


# ---------------------------------------------------------------- METAR 実測

def fetch_metars(icaos: list[str], *, chunk: int = 100) -> tuple[dict[str, dict], list[str]]:
    """複数 ICAO の最新 METAR をまとめて取得し、(icao → 観測 dict, 失敗の理由) を返す。

    通報の無い局は結果に含まれない(呼び出し側で欠落を許容する)。
    1 回の問い合わせが失敗しても、残りは続ける(403・429 はそこでやめる)。
    """
    result: dict[str, dict] = {}
    errors: list[str] = []
    for i in range(0, len(icaos), chunk):
        asked = set(icaos[i:i + chunk])
        try:
            _, _, body = http_get(AWC_METAR_URL.format(ids=",".join(icaos[i:i + chunk])), retry=1)
            # どの局にも通報が無いと、本文が空(204)で返る
            rows = json.loads(body) if body.strip() else []
            found = {}
            for r in rows:
                icao = r.get("icaoId")
                if icao not in asked:   # 局名はファイル名になるので、聞いた局だけを通す
                    continue
                found[icao] = {
                    "icao": icao,
                    "time": r.get("reportTime"),
                    "temp": r.get("temp"),
                    "dewp": r.get("dewp"),
                    "wdir": r.get("wdir"),
                    "wspd_kt": r.get("wspd"),
                    "wgst_kt": r.get("wgst"),
                    "visib": r.get("visib"),
                    "wx": r.get("wxString"),
                    "clouds": r.get("clouds") or [],
                    "flt_cat": r.get("fltCat"),
                    "raw": r.get("rawOb"),
                    "source": "aviationweather.gov",
                }
            result.update(found)
        except Exception as e:
            errors.append(repr(e))
            if getattr(e, "code", None) in BLOCKED:
                break
        time.sleep(REQUEST_INTERVAL)
    return result, errors
