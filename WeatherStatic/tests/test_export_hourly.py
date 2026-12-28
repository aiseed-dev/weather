#!/usr/bin/env python3
"""export_hourly.py（時別値 → R2 に置く CSV）を確かめる。

この CSV はダウンロードの頁がそのまま読み、人も AI も使う。一番まずいのは
「欠測が 0 になる」「時刻が 1 時間ずれる」「index.json にある年のファイルが無い」なので、
そこを見る。通信はしない（地点名は作り物の stations.json）。
"""
import csv
import gzip
import io
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

WS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WS))

import export_hourly as ex  # noqa: E402

results: list[bool] = []


def expect(name: str, good: bool) -> None:
    print(f"  {'OK' if good else 'NG'} {name}")
    results.append(bool(good))


def hours(y0: int, y1: int) -> list[datetime]:
    t, end = datetime(y0, 1, 1, 1), datetime(y1 + 1, 1, 1)
    return [t + timedelta(hours=i) for i in range(int((end - t).total_seconds() // 3600) + 1)]


def jma_time(t: datetime) -> str:
    return f"{t.year}/{t.month}/{t.day} {t.hour}:00:00" if t.hour else f"{t.year}/{t.month}/{t.day} 00:00:00"


def write_npz(data: Path, code: int, y0: int, y1: int, values: dict[datetime, float]) -> None:
    ts = hours(y0, y1)
    temp = np.full(len(ts), ex.FILL, np.int16)
    qual = np.zeros(len(ts), np.int8)
    homog = np.ones(len(ts), np.int8)
    for t, v in values.items():
        i = int((t - ts[0]).total_seconds() // 3600)
        temp[i], qual[i] = round(v * 10), 8
    p = data / "hourly_obs" / str(code) / f"{y0}-{y1}.npz"
    p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(p, temp=temp, quality=qual, homog=homog)


def write_csv(data: Path, job: str, code: int, y0: int, y1: int, head: list[str], blank: str, rows: dict) -> Path:
    """head は見出しの行（地点名の行より後ろ）。rows に無い時刻は blank。"""
    lines = ["ダウンロードした時刻：2026/12/28 09:42:17", "", ",地点", *head]
    lines += [f"{jma_time(t)},{rows.get(t, blank)}" for t in hours(y0, y1)]
    p = data / "obsdl" / job / str(code) / f"{y0}-{y1}.csv.gz"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(("\r\n".join(lines) + "\r\n").encode("cp932"), mtime=0))
    return p


TEMP_HEAD = ["年月日時,気温(℃),気温(℃),気温(℃)", ",,品質情報,均質番号"]
ALL_HEAD = [
    "年月日時," + ",".join(["気温(℃)"] * 3 + ["降水量(mm)"] * 4 + ["日照時間(時間)"] * 4
                          + ["風速(m/s)"] * 5 + ["相対湿度(％)"] * 3 + ["降雪(cm)"]),
    ",,,,,,,,,,,,,,風向,風向,,,,,",
    ",,品質情報,均質番号,,現象なし情報,品質情報,均質番号,,現象なし情報,品質情報,均質番号,,品質情報,,品質情報,均質番号,,品質情報,均質番号,",
]
ALL_BLANK = ",0,1,,1,0,1,,1,0,1,,0,,0,1,,0,1,"


def read(out: Path, code: int, year: int) -> dict[str, dict]:
    with gzip.open(out / str(code) / f"{year}.csv.gz", "rt", encoding="utf-8") as f:
        return {r["time"]: r for r in csv.DictReader(f)}


def snapshot(out: Path) -> dict[str, tuple[bytes, int]]:
    return {p.relative_to(out).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in out.rglob("*") if p.is_file()}


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    data, out = tmp / "data", tmp / "dist" / "hourly"
    names = {47895: "徳島", 1234: "山"}
    write_npz(data, 47895, 1991, 1996, {datetime(1991, 1, 1, 1): -0.04, datetime(1992, 1, 1, 0): 3.0,
                                        datetime(1996, 6, 1, 12): 20.0})
    # 2024 年の全項目。4 時間目は欠測、5 時間目は静穏
    write_csv(data, "temp-hour", 47895, 2024, 2024, ALL_HEAD, ALL_BLANK, {
        datetime(2024, 1, 1, 1): "10.4,8,1,0,1,8,1,0.5,0,8,1,3.6,8,西北西,8,1,64,8,1,0",
        datetime(2024, 1, 1, 4): ",1,1,,1,1,1,,1,1,1,,1,,1,1,,1,1,",
        datetime(2024, 1, 1, 5): "9.0,4,2,0.0,0,8,1,0,1,8,1,0.2,8,静穏,8,1,65,5,1,0",
        datetime(2025, 1, 1, 0): "5.0,8,2,1.5,0,8,1,0,1,8,1,1.0,8,北,8,1,70,8,1,0"})

    print("1 回目")
    expect("失敗なし", ex.export(data, out, names, 2) == 0)
    idx = json.loads((out / "index.json").read_text(encoding="utf-8"))
    st = idx["stations"]["47895"]
    expect("値の無い年（1993〜1995）は範囲にもファイルにも無い",
           st["temp"] == [[1991, 1991], [1996, 1996], [2024, 2024]]
           and sorted(p.name for p in (out / "47895").iterdir())
           == ["1991.csv.gz", "1996.csv.gz", "2024.csv.gz"])
    expect("気温の無い項目は 2024 年だけ", st["precip"] == [[2024, 2024]] and "pressure" not in st)
    r91 = read(out, 47895, 1991)
    keys = list(r91)
    expect("1 年 = 1/1 01:00 〜 翌 1/1 00:00", len(keys) == 8760 and keys[0] == "1991-01-01T01:00"
           and keys[-1] == "1992-01-01T00:00")
    with gzip.open(out / "47895" / "1991.csv.gz", "rt", encoding="utf-8") as f:
        expect("見出し", f.readline().rstrip("\n") ==
               "time,station_code,station_name,temp,precip,sun,wind_speed,wind_dir,humidity,pressure,"
               "temp_q,precip_q,sun_q,wind_speed_q,wind_dir_q,humidity_q,pressure_q,temp_homog")
    expect("-0.0 にしない", r91["1991-01-01T01:00"]["temp"] == "0.0")
    expect("翌年 0 時は前の年", r91["1992-01-01T00:00"]["temp"] == "3.0")
    e = r91["1991-01-01T02:00"]
    expect("欠測は空欄（0 にしない）", e["temp"] == e["temp_q"] == e["temp_homog"] == e["precip"] == "")
    r = read(out, 47895, 2024)
    a, b, c = (r[f"2024-01-01T0{h}:00"] for h in (1, 4, 5))
    expect("全項目", (a["temp"], a["precip"], a["sun"], a["wind_speed"], a["wind_dir"], a["humidity"], a["pressure"])
           == ("10.4", "0.0", "0.5", "3.6", "西北西", "64.0", ""))
    expect("欠測の行は値が空で品質 1", b["temp"] == b["precip"] == b["wind_dir"] == "" and b["temp_q"] == "1")
    expect("静穏と品質と均質番号", (c["wind_dir"], c["temp_q"], c["humidity_q"], c["temp_homog"])
           == ("静穏", "4", "5", "2"))
    expect("知らない項目（降雪）は無視", "降雪" not in (out / "README.txt").read_text(encoding="utf-8-sig"))

    print("同じ入力")
    before = snapshot(out)
    ex.export(data, out, names, 2)
    expect("何も書き換えない", snapshot(out) == before)
    other = tmp / "other" / "hourly"
    ex.export(data, other, names, 1)
    expect("別の場所に作っても同じバイト列", {k: v[0] for k, v in snapshot(other).items()}
           == {k: v[0] for k, v in before.items()})

    print("入力が増える")
    write_csv(data, "temp-hour", 1234, 2021, 2021, TEMP_HEAD, ",0,1", {datetime(2021, 3, 1, 9): "-4.5,8,1"})
    # 後から取った別の仕事の CSV が、npz の値を訂正する（欠測にする）
    write_csv(data, "fix-hour", 47895, 1996, 1996, TEMP_HEAD, ",0,1", {datetime(1996, 6, 1, 12): ",1,1"})
    ex.export(data, out, names, 2)
    after = snapshot(out)
    idx = json.loads(after["index.json"][0])
    expect("地点が増える", idx["stations"]["1234"] == {"temp": [[2021, 2021]]} and "1234/2021.csv.gz" in after)
    expect("欠測への訂正で 1996 年が無くなる", "47895/1996.csv.gz" not in after
           and idx["stations"]["47895"]["temp"] == [[1991, 1991], [2024, 2024]])
    expect("変わらない年は書き直さない", after["47895/1991.csv.gz"] == before["47895/1991.csv.gz"])

    print("壊れた入力")
    bad = data / "obsdl" / "temp-hour" / "1234" / "2022-2022.csv.gz"
    bad.write_bytes(b"not gzip")
    expect("失敗を返し、前の出力は残る", ex.export(data, out, names, 2) == 1
           and (out / "1234" / "2021.csv.gz").is_file()
           and "1234" in json.loads((out / "index.json").read_text(encoding="utf-8"))["stations"])
    bad.unlink()
    expect("入力が無い場所を指しても消さない", ex.export(tmp / "none", out, names, 1) == 1
           and (out / "index.json").is_file())

    print("頁の読み方")
    node = shutil.which("node")
    if not node:
        print("  （node が無いので飛ばします）")
    else:
        # data-download.js の parseHours と years を、そのまま取り出して動かす
        script = r"""
const fs = require("fs"), zlib = require("zlib");
const src = fs.readFileSync(process.argv[1], "utf8"), out = process.argv[2];
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b));
const hindex = JSON.parse(fs.readFileSync(out + "/index.json"));
eval(cut("var ELH = [", "var $ = ") + cut("function parseHours", "function loadHours"));
const res = {};
for (const code of Object.keys(hindex.stations)) for (const y of years(code)) {
    const p = parseHours(zlib.gunzipSync(fs.readFileSync(out + "/" + code + "/" + y + ".csv.gz")).toString());
    res[code + "/" + y] = [p.t.length, p.t[0] - Date.UTC(y, 0, 1) / 3600000,
        p.col.temp.filter(v => v === v).length, p.col.wind_dir.filter(v => typeof v === "string").length];
}
console.log(JSON.stringify(res));
"""
        got = json.loads(subprocess.run([node, "-e", script, str(WS / "assets/js/data-download.js"), str(out)],
                                        capture_output=True, text=True, check=True).stdout)
        expect("index の年がすべて読め、1 時から始まる", got == {
            "1234/2021": [8760, 1, 1, 0], "47895/1991": [8760, 1, 2, 0], "47895/2024": [8784, 1, 3, 3]})

    shutil.rmtree(tmp)
    print(f"{sum(results)}/{len(results)} OK")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
