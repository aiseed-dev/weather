# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""世界の天気(fetch_world.py)の取得と、public/ への写し。

met.no と aviationweather.gov の代わりに、手元に立てた偽のサーバーへ聞く(外には出ない)。
"""

import json
import re
import sys
import threading
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

SITE = Path(__file__).resolve().parents[2] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import fetch_world as fw  # noqa: E402
from weatherlib import world  # noqa: E402

LAST_MODIFIED = "Wed, 30 Dec 2026 00:00:00 GMT"
FORECAST = {"properties": {
    "meta": {"updated_at": "2026-12-30T00:00:00Z"},
    "timeseries": [{"time": "2026-12-30T00:00:00Z", "data": {
        "instant": {"details": {"air_temperature": 3.5, "wind_speed": 2.0}},
        "next_1_hours": {"summary": {"symbol_code": "cloudy"},
                         "details": {"precipitation_amount": 0.2}}}}]}}


def city(place, lat, icao="", forecast=True, tz="Europe/London"):
    return {"place": place, "name": place, "lat": lat, "lng": 1.0, "tz": tz,
            "icao": icao, "forecast": forecast}


CITIES = [city("Europe/London", 51.123456, "EGLL"),
          city("America/Argentina/Buenos_Aires", -34.6, "SAEZ"),
          city("Asia/Tokyo", 35.68, "RJTT", forecast=False, tz="Asia/Tokyo")]


class Fake:
    """偽の met.no と aviationweather。緯度ごとに応答を変えられる。"""

    def __init__(self):
        self.metno = []          # (緯度, If-Modified-Since)
        self.awc = []            # 聞かれた局の並び
        self.status = {}         # 緯度 → 状態コード("bad" は壊れた本文)
        self.default = 200
        self.awc_status = 200
        self.reporting = None    # 通報のある局(None は全部)
        self.expires = timedelta(minutes=-1)    # 応答の Expires(今との差)


@pytest.fixture
def fake(monkeypatch):
    state = Fake()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body=b"", **headers):
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k.replace("_", "-"), v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path == "/metar":
                ids = q["ids"][0].split(",")
                state.awc.append(ids)
                if state.awc_status != 200:
                    return self.reply(state.awc_status)
                rows = [{"icaoId": i, "temp": 5, "reportTime": "2026-12-30T00:00:00Z"}
                        for i in ids if state.reporting is None or i in state.reporting]
                return self.reply(200, json.dumps(rows).encode()) if rows else self.reply(204)
            lat = float(q["lat"][0])
            since = self.headers.get("If-Modified-Since")
            state.metno.append((lat, since))
            status = state.status.get(lat, state.default)
            expires = format_datetime(datetime.now(timezone.utc) + state.expires, usegmt=True)
            if status == "bad":
                return self.reply(200, b"{}", Expires=expires, Last_Modified=LAST_MODIFIED)
            if status == 200 and since == LAST_MODIFIED:
                return self.reply(304, Expires=expires)
            body = json.dumps(FORECAST).encode() if status == 200 else b""
            return self.reply(status, body, Expires=expires, Last_Modified=LAST_MODIFIED)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(world, "METNO_URL", base + "/forecast?lat={lat}&lon={lon}")
    monkeypatch.setattr(world, "AWC_METAR_URL", base + "/metar?ids={ids}")
    monkeypatch.setattr(world, "REQUEST_INTERVAL", 0)
    monkeypatch.setattr(world, "RETRY_WAIT", 0)
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setattr(fw, "MASTER", tmp_path / "master")
    monkeypatch.setattr(fw, "WORLD", tmp_path / "data" / "world")
    monkeypatch.setattr(fw, "STATE", tmp_path / "data" / "world_state.json")
    monkeypatch.setattr(fw, "LOCK", tmp_path / "data" / "world.lock")
    set_cities(tmp_path, CITIES)
    return tmp_path


def set_cities(tree, cities):
    path = tree / "master" / "world_cities.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"cities": cities}), encoding="utf-8")


def read(tree, rel):
    return json.loads((tree / "data" / rel).read_text(encoding="utf-8"))


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def snapshot(root):
    return {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in root.rglob("*.json")}


def age(tree, hours=6):
    """控えの「聞いた時刻」を古くして、次の回で聞き直すようにする。"""
    state = read(tree, "world_state.json")
    for s in state.values():
        for key in ("checked", "tried"):
            if key in s:
                s[key] = fw.stamp(datetime.fromisoformat(s[key]) - timedelta(hours=hours))
    (tree / "data" / "world_state.json").write_text(json.dumps(state), encoding="utf-8")


def many(n):
    return [city(f"Test/City_{i:03d}", float(i)) for i in range(n)]


# ---------------------------------------------------------------- パスと中身

def test_paths_are_lowercase_and_contents_keep_case(fake, tree):
    assert fw.main([]) == 0
    assert files(tree / "data" / "world") == [
        "forecast/america/argentina/buenos_aires.json", "forecast/europe/london.json",
        "index.json", "metar/egll.json", "metar/rjtt.json", "metar/saez.json"]
    assert read(tree, "world/forecast/europe/london.json")["place"] == "Europe/London"
    assert read(tree, "world/metar/rjtt.json")["icao"] == "RJTT"
    index = read(tree, "world/index.json")
    assert index["forecast"] == ["Europe/London", "America/Argentina/Buenos_Aires"]
    assert index["metar"] == ["EGLL", "RJTT", "SAEZ"]
    assert index["forecast_updated"] and index["metar_updated"]
    # 緯度経度は小数 4 桁まで
    assert (51.1235, None) in fake.metno


def test_japan_has_no_forecast(fake, tree):
    fw.main([])
    assert 35.68 not in [lat for lat, _ in fake.metno]
    assert not (tree / "data" / "world" / "forecast" / "asia").exists()
    master = json.loads((SITE / "master" / "world_cities.json").read_text(encoding="utf-8"))
    japan = [c for c in master["cities"] if c["tz"] == "Asia/Tokyo" or c["icao"].startswith(("RJ", "RO"))]
    assert japan and not any(c["forecast"] for c in japan)


def test_lowercase_names_do_not_collide_in_the_real_master():
    cities = json.loads((SITE / "master" / "world_cities.json").read_text(encoding="utf-8"))["cities"]
    for values in ({c["place"] for c in cities}, {c["icao"] for c in cities if c["icao"]}):
        assert len({v.lower() for v in values}) == len(values)
    assert len({c["place"] for c in cities}) == len(cities)
    assert all(re.fullmatch(r"[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*", c["place"]) for c in cities)
    assert all(re.fullmatch(r"[A-Z0-9]{4}", c["icao"]) for c in cities if c["icao"])


# ---------------------------------------------------------------- met.no の決まり

def test_second_run_sends_if_modified_since_and_keeps_the_file_on_304(fake, tree, capsys):
    fw.main(["--forecast-only"])
    path = tree / "data" / "world" / "forecast" / "europe" / "london.json"
    before = (path.stat().st_ino, path.stat().st_mtime_ns)
    age(tree)
    fake.metno.clear()
    assert fw.main(["--forecast-only"]) == 0
    assert [since for _, since in fake.metno] == [LAST_MODIFIED, LAST_MODIFIED]
    assert (path.stat().st_ino, path.stat().st_mtime_ns) == before
    assert "新しい 0・変わらない 2・失敗 0" in capsys.readouterr().out
    # 304 でも Last-Modified の控えは残る
    assert read(tree, "world_state.json")["Europe/London"]["last_modified"] == LAST_MODIFIED


def test_does_not_ask_before_expires_or_within_five_hours(fake, tree):
    fake.expires = timedelta(hours=8)
    fw.main(["--forecast-only"])
    fake.metno.clear()
    age(tree, hours=6)          # 5 時間はたったが、Expires の前
    fw.main(["--forecast-only"])
    assert fake.metno == []

    fake.expires = timedelta(minutes=-1)
    for s in (tree / "data" / "world_state.json",):
        s.unlink()
    fw.main(["--forecast-only"])
    fake.metno.clear()
    fw.main(["--forecast-only"])        # Expires は過ぎたが、確かめたばかり
    assert fake.metno == []


@pytest.mark.parametrize("status", [403, 429])
def test_stops_when_refused(fake, tree, status):
    set_cities(tree, many(4))
    fake.status = {1.0: status}
    assert fw.main(["--forecast-only"]) == 0
    assert [lat for lat, _ in fake.metno] == [0.0, 1.0]


def test_all_refused_exits_1(fake, tree):
    fake.default = 403
    fake.awc_status = 403
    assert fw.main([]) == 1
    assert len(fake.metno) == 1 and len(fake.awc) == 1


# ---------------------------------------------------------------- 失敗しても止めない

@pytest.mark.parametrize("status", [500, "bad"])
def test_one_city_fails_and_the_previous_value_stays(fake, tree, capsys, status):
    set_cities(tree, many(3))
    fw.main(["--forecast-only"])
    path = tree / "data" / "world" / "forecast" / "test" / "city_001.json"
    before = path.read_bytes()
    state = read(tree, "world_state.json")
    state["Test/City_001"].pop("last_modified")
    (tree / "data" / "world_state.json").write_text(json.dumps(state))
    age(tree)
    fake.metno.clear()
    fake.status = {1.0: status}
    capsys.readouterr()
    assert fw.main(["--forecast-only"]) == 0
    assert len(fake.metno) == 3             # 取り直さず、次の都市へ
    assert path.read_bytes() == before
    assert "変わらない 2・失敗 1" in capsys.readouterr().out
    assert len(read(tree, "world/index.json")["forecast"]) == 3


def test_five_failures_in_a_row_stop_and_failed_cities_go_to_the_back(fake, tree):
    set_cities(tree, many(8))
    fake.status = {float(i): 500 for i in range(5)}
    assert fw.main(["--forecast-only"]) == 1
    assert [lat for lat, _ in fake.metno] == [0.0, 1.0, 2.0, 3.0, 4.0]
    fake.metno.clear()
    assert fw.main(["--forecast-only"]) == 0        # いつも失敗する都市は後ろへ
    assert [lat for lat, _ in fake.metno] == [5.0, 6.0, 7.0, 0.0, 1.0, 2.0, 3.0, 4.0]
    assert len(read(tree, "world/index.json")["forecast"]) == 3


def test_metar_failure_does_not_stop_the_forecast(fake, tree, capsys):
    fake.awc_status = 500
    assert fw.main([]) == 0
    index = read(tree, "world/index.json")
    assert len(index["forecast"]) == 2 and index["metar"] == []
    assert "metar_updated" not in index
    assert "METAR 0/3 局" in capsys.readouterr().out


def test_forecast_failure_does_not_stop_metar(fake, tree):
    fake.default = 500
    assert fw.main([]) == 0
    index = read(tree, "world/index.json")
    assert index["metar"] == ["EGLL", "RJTT", "SAEZ"] and index["forecast"] == []
    assert "forecast_updated" not in index


def test_station_without_report_keeps_the_previous_value(fake, tree):
    fw.main(["--metar-only"])
    before = (tree / "data" / "world" / "metar" / "egll.json").read_bytes()
    fake.reporting = {"RJTT"}
    fw.main(["--metar-only"])
    assert (tree / "data" / "world" / "metar" / "egll.json").read_bytes() == before
    assert read(tree, "world/index.json")["metar"] == ["EGLL", "RJTT", "SAEZ"]
    fake.reporting = set()          # どの局にも通報が無いと 204
    assert fw.main(["--metar-only"]) == 1


# ---------------------------------------------------------------- ならし

def test_first_run_takes_all_then_110_oldest(fake, tree):
    set_cities(tree, many(250))
    fw.main(["--forecast-only"])
    assert len(fake.metno) == 250
    age(tree)
    # 番号の大きい都市ほど前に聞いたことにする
    state = read(tree, "world_state.json")
    for i in range(250):
        s = state[f"Test/City_{i:03d}"]
        s["tried"] = fw.stamp(datetime.fromisoformat(s["tried"]) - timedelta(minutes=i))
    (tree / "data" / "world_state.json").write_text(json.dumps(state))
    fake.metno.clear()
    fw.main(["--forecast-only"])
    assert [lat for lat, _ in fake.metno] == [float(i) for i in range(249, 139, -1)]

    # まだ取っていない都市は、上限の外で取る
    set_cities(tree, many(253))
    fake.metno.clear()
    fw.main(["--forecast-only"])
    asked = [lat for lat, _ in fake.metno]
    assert len(asked) == 3 + 110 and asked[:3] == [250.0, 251.0, 252.0]


# ---------------------------------------------------------------- 都市マスターと二重起動

def test_removes_files_of_cities_gone_from_master(fake, tree):
    fw.main([])
    set_cities(tree, CITIES[:1])
    fw.main(["--metar-only"])
    assert files(tree / "data" / "world") == ["forecast/europe/london.json", "index.json", "metar/egll.json"]
    assert not (tree / "data" / "world" / "forecast" / "america").exists()
    assert read(tree, "world/index.json")["forecast"] == ["Europe/London"]
    assert list(read(tree, "world_state.json")) == ["Europe/London"]


@pytest.mark.parametrize("content", ['{"cities": []}', "{", None])
def test_bad_master_removes_nothing(fake, tree, content):
    fw.main([])
    before = files(tree / "data")
    master = tree / "master" / "world_cities.json"
    master.unlink() if content is None else master.write_text(content)
    fake.awc.clear()
    with pytest.raises(SystemExit) as e:
        fw.main([])
    assert e.value.code and files(tree / "data") == before and fake.awc == []


def test_second_process_quits_at_once(fake, tree, capsys):
    with fw.store_lock(0, path=fw.LOCK):
        assert fw.main([]) == 0
    assert fake.awc == [] and fake.metno == []
    assert "何もしません" in capsys.readouterr().out


# ---------------------------------------------------------------- public/ へ写す

def test_sync_copies_only_changes_and_survives_sweep(fake, tree, monkeypatch):
    import generate
    public = tree / "public"
    monkeypatch.setattr(generate, "PUBLIC", public)
    monkeypatch.setattr(generate, "DATA", tree / "data")
    dst = public / "data" / "world"

    generate.build_world()                  # data/world/ が無ければ何もしない
    assert not public.exists()
    fw.main([])
    assert not public.exists()              # fetch_world は public/ に触らない

    (tree / "data" / "world" / "forecast" / ".x.json.tmp").write_text("{")
    generate.build_world()
    generate.sweep_uppercase()
    want = [f for f in files(tree / "data" / "world") if not f.endswith(".tmp")]
    assert files(dst) == want

    before = snapshot(dst)
    generate.build_world()                  # 変わらなければ触らない
    assert snapshot(dst) == before

    (tree / "data" / "world" / "metar" / "egll.json").write_text('{"icao":"EGLL"}')
    (tree / "data" / "world" / "forecast" / "europe" / "london.json").unlink()
    generate.build_world()
    after = snapshot(dst)
    assert [p.name for p in after if after[p] != before[p]] == ["egll.json"]
    assert not (dst / "forecast" / "europe").exists()


def test_sync_failure_does_not_stop_the_site(tree, monkeypatch, capsys):
    import generate

    def boom(*args):
        raise OSError("disk full")

    monkeypatch.setattr(world, "sync_world", boom)
    generate.build_world()
    assert "写せませんでした" in capsys.readouterr().out
