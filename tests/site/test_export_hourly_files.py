# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""WeatherStatic/export_hourly_files.py: 1 時間ごとの値の NetCDF と Excel が、入力と CSV に合うこと。

通信はしない（入力も地点の一覧も作り物）。Excel の試験は officework と openpyxl が要る。"""

import csv
import gzip
import hashlib
import io
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import netCDF4
import numpy as np
import pytest

SITE = Path(__file__).resolve().parents[2] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import export_excel  # noqa: E402
import export_hourly as ex  # noqa: E402
import export_hourly_files as hf  # noqa: E402

STATIONS = [{"code": 47895, "name": "徳島", "lat": 34.07, "lon": 134.57, "alt": 2},
            {"code": 1234, "name": "=山", "lat": 35.0, "lon": 135.0, "alt": None}]
T = datetime


def hours(y0: int, y1: int) -> list[datetime]:
    t, end = T(y0, 1, 1, 1), T(y1 + 1, 1, 1)
    return [t + timedelta(hours=i) for i in range(int((end - t).total_seconds() // 3600) + 1)]


def write_npz(data: Path, code: int, y0: int, y1: int, values: dict) -> None:
    """values は {時刻: (値, 品質)}。"""
    ts = hours(y0, y1)
    temp = np.full(len(ts), ex.FILL, np.int16)
    qual, homog = np.zeros(len(ts), np.int8), np.ones(len(ts), np.int8)
    for t, (v, q) in values.items():
        i = int((t - ts[0]).total_seconds() // 3600)
        temp[i], qual[i] = ex.FILL if v is None else round(v * 10), q
    p = data / "hourly_obs" / str(code) / f"{y0}-{y1}.npz"
    p.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(p, temp=temp, quality=qual, homog=homog)


def write_csv(data: Path, job: str, code: int, y: int, head: list[str], blank: str, rows: dict) -> None:
    lines = ["ダウンロードした時刻：2026/12/28 09:42:17", "", ",地点", *head]
    lines += [f"{t.year}/{t.month}/{t.day} {t.hour}:00:00,{rows.get(t, blank)}" for t in hours(y, y)]
    p = data / "obsdl" / job / str(code) / f"{y}-{y}.csv.gz"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(("\r\n".join(lines) + "\r\n").encode("cp932"), mtime=0))


# 降水量と風向
HEAD = ["年月日時,降水量(mm),降水量(mm),降水量(mm),降水量(mm),風速(m/s),風速(m/s),風速(m/s),風速(m/s),風速(m/s)",
        ",,,,,,,風向,風向,",
        ",,現象なし情報,品質情報,均質番号,,品質情報,,品質情報,均質番号"]
BLANK = ",1,0,1,,0,,0,1"


def make_data(data: Path, changed: bool = False) -> None:
    write_npz(data, 47895, 1996, 1996, {
        T(1996, 1, 1, 1): (-3.5, 8), T(1996, 2, 1, 0): (1.0, 8), T(1996, 2, 29, 12): (12.3, 4),
        T(1996, 3, 1, 0): (4.5, 8), T(1996, 3, 1, 1): (None, 1), T(1996, 3, 2, 0): (5.0, 8),
        T(1997, 1, 1, 0): (7.0, 8)})
    write_npz(data, 1234, 1996, 1996, {T(1996, 2, 29, 12): (-0.4, 8), T(1996, 7, 1, 1): (25.0, 5)})
    write_csv(data, "rain-hour", 1234, 1997, HEAD, BLANK, {
        T(1997, 1, 1, 1): "0.5,0,8,1,3.2,8,南南西,8,1",
        T(1997, 12, 31, 23): ("9.0" if changed else "1.5") + ",0,4,1,0.2,8,静穏,8,1"})


def run(tmp: Path, span=None) -> Path:
    out = tmp / "dist" / "hourly"
    assert hf.export(tmp / "data", out, STATIONS, 2, span) == 0
    return out


@pytest.fixture()
def made(tmp_path):
    make_data(tmp_path / "data")
    return tmp_path, run(tmp_path)


def read_nc(path: Path) -> dict:
    """{(地点番号, 時刻の文字): {変数: 整数のままの値}}。欠測の変数は入れない。"""
    with netCDF4.Dataset(path) as ds:
        ds.set_auto_maskandscale(False)
        base = np.datetime64(ds["time"].units.removeprefix("minutes since ").removesuffix("+09:00"), "m")
        times = [str(base + np.timedelta64(int(x), "m")) for x in ds["time"][:]]
        out = {(int(c), t): {} for c in ds["station_code"][:] for t in times}
        for name, v in ds.variables.items():
            if v.dimensions != ("station", "time"):
                continue
            a, fill = v[:, :], v.getncattr("_FillValue")
            for i, c in enumerate(ds["station_code"][:]):
                for j in np.nonzero(a[i] != fill)[0]:
                    out[int(c), times[j]][name] = int(a[i, j])
    return out


def months_of(out: Path) -> dict:
    got: dict = {}
    for p in sorted((out / "months").glob("*.nc")):
        part = read_nc(p)
        assert not set(part) & set(got)                       # 月の境目で重ならない
        got.update(part)
    return got


def test_months_match_stations(made):
    _, out = made
    months = months_of(out)
    stations: dict = {}
    for s in STATIONS:
        stations.update(read_nc(out / "stations" / f"{s['code']}.nc"))
    assert {k: v for k, v in months.items() if v} == {k: v for k, v in stations.items() if v}


def test_quality_only_years_outside_the_range(tmp_path):
    """観測が始まる前の「欠測」だけの年は、月にも地点のファイルにも入れない（両方をそろえる）。"""
    data = tmp_path / "data"
    write_npz(data, 47895, 1995, 1996, {T(1995, 3, 1, 1): (1.0, 8), T(1996, 3, 1, 1): (2.0, 8)})
    write_npz(data, 1234, 1995, 1996, {T(1995, 3, 1, 1): (None, 1), T(1996, 3, 1, 1): (3.0, 8)})
    out = run(tmp_path)
    assert months_of(out)[1234, "1995-03-01T01:00"] == {}
    with netCDF4.Dataset(out / "stations" / "1234.nc") as ds:
        assert ds["time"].units == "minutes since 1996-01-01T00:00:00+09:00"


def test_csv_matches(made):
    tmp, out = made
    assert ex.export(tmp / "data", out, {s["code"]: s["name"] for s in STATIONS}, 1) == 0
    months = months_of(out)
    seen = 0
    for p in out.glob("[0-9]*/*.csv.gz"):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                got = months.get((int(row["station_code"]), row["time"]), {})
                want = {}
                for eid in ex.IDS:
                    if row[eid]:
                        want[eid] = (ex.DIRECTIONS.index(row[eid]) if eid == ex.TEXT
                                     else round(float(row[eid]) * 10))
                    if row[f"{eid}_q"]:
                        want[f"{eid}_q"] = int(row[f"{eid}_q"])
                if row["temp_homog"]:
                    want["temp_homog"] = int(row["temp_homog"])
                assert got == want, (p, row["time"])
                seen += bool(want)
    assert seen > 5


def test_boundaries_and_variables(made):
    _, out = made
    assert sorted(p.stem for p in (out / "months").glob("*.nc")) == [
        "1996-01", "1996-02", "1996-03", "1996-07", "1996-12", "1997-01", "1997-12"]
    with netCDF4.Dataset(out / "months" / "1996-02.nc") as ds:
        assert len(ds.dimensions["time"]) == 29 * 24                       # うるう年
        assert ds["time"].units == "minutes since 1996-02-01T00:00:00+09:00"
        assert ds["time"][0] == 60 and ds["time"][-1] == 29 * 24 * 60
        assert ds.time_coverage == "1996-02-01T01:00+09:00..1996-03-01T00:00+09:00"
        assert list(ds["station_code"][:]) == [1234, 47895]
        # 入力のどこかにある項目は、どの月にもある。無い項目は置かない
        assert {"temp", "temp_q", "temp_homog", "precip", "wind_dir", "wind_speed"} <= set(ds.variables)
        assert "sun" not in ds.variables and "humidity" not in ds.variables
        assert ds["temp"].dtype == np.int16 and ds["temp"].scale_factor == 0.1
        assert ds["temp_q"].dtype == np.int8 and ds.license and ds.attribution
        assert np.ma.is_masked(ds["alt"][0])
        assert ds["temp"].chunking() == [2, 29 * 24]
    months = months_of(out)
    assert months[47895, "1996-02-01T00:00"]["temp"] == 10                 # 翌月 1 日 0 時は前の月
    assert months[47895, "1997-01-01T00:00"]["temp"] == 70
    assert months[47895, "1996-03-01T01:00"] == {"temp_q": 1}              # 欠測は 0 にしない
    assert months[1234, "1997-12-31T23:00"]["wind_dir"] == 0               # 静穏
    with netCDF4.Dataset(out / "stations" / "47895.nc") as ds:
        assert len(ds.dimensions["time"]) == 366 * 24
        assert "precip" not in ds.variables                                # この地点に無い項目


def test_xarray(made):
    xr = pytest.importorskip("xarray")
    _, out = made
    with xr.open_dataset(out / "months" / "1996-02.nc") as ds:
        # xarray は +09:00 を UTC に直す。日本時間の 2 月 1 日 01:00 は、UTC の 1 月 31 日 16:00
        assert str(ds.time.values[0])[:16] == "1996-01-31T16:00"
        row = ds.sel(time="1996-02-29T03:00").isel(station=1)              # 日本時間の 12 時
        assert float(row.temp) == pytest.approx(12.3) and int(row.temp_q) == 4
        assert np.isnan(ds.temp.isel(station=1, time=0))
        assert ds.temp.attrs["units"] == "degC"


def test_time_jst(tmp_path):
    """time_jst は日本時間の座標。日ごとのまとめは、1 時間を引いた日付で気象庁の 1 日（1〜24 時）になる。"""
    xr = pytest.importorskip("xarray")
    values = {t: ((i * 37) % 301 / 10 - 10, 8) for i, t in enumerate(hours(1996, 1996))}
    write_npz(tmp_path / "data", 47895, 1996, 1996, values)
    out = run(tmp_path)
    with xr.open_dataset(out / "months" / "1996-07.nc") as ds:
        assert "time_jst" in ds.coords and ds.time_jst.dims == ("time",)
        assert str(ds.time_jst.values[0])[:16] == "1996-07-01T01:00"
        assert str(ds.time_jst.values[-1])[:16] == "1996-08-01T00:00"
        assert "time_jst" in ds.temp.coords and "time_jst" in ds.temp_q.coords
        day = ds.swap_dims(time="time_jst").sel(time_jst="1996-07-15")
        assert [str(t)[:16] for t in day.time_jst.values] == [f"1996-07-15T{h:02d}:00" for h in range(24)]

        temp = ds.temp.isel(station=0)
        date_of = (temp.time_jst - np.timedelta64(1, "h")).dt.floor("D").rename("day")
        blocks = temp.values.reshape(31, 24)                  # 1 日 01:00 から 24 時間ずつ
        for name in ("max", "min"):
            got = getattr(temp.groupby(date_of), name)()
            assert str(got.day.values[0])[:10] == "1996-07-01" and got.sizes["day"] == 31
            np.testing.assert_array_equal(got.values, getattr(blocks, name)(axis=1))
    with netCDF4.Dataset(out / "stations" / "47895.nc") as ds:
        assert ds["time_jst"].units == "minutes since 1996-01-01 00:00:00"
        assert ds["time_jst"].dtype == ds["time"].dtype and ds["time_jst"].filters() == ds["time"].filters()
        assert np.array_equal(ds["time_jst"][:], ds["time"][:])


def snapshot(out: Path) -> dict:
    return {p.relative_to(out).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in out.rglob("*") if p.is_file()}


def test_second_run_writes_nothing(made):
    tmp, out = made
    before = snapshot(out)
    run(tmp)
    assert snapshot(out) == before
    # 控えを消して全部作り直しても、同じバイト列なので置き換えない
    out.with_name(".hourly.files.state.json").unlink()
    run(tmp)
    assert snapshot(out) == before


def test_change_one_station(made):
    tmp, out = made
    before = snapshot(out)
    make_data_path = tmp / "data"
    write_csv(make_data_path, "rain-hour", 1234, 1997, HEAD, BLANK, {
        T(1997, 1, 1, 1): "0.5,0,8,1,3.2,8,南南西,8,1", T(1997, 12, 31, 23): "9.0,0,4,1,0.2,8,静穏,8,1"})
    run(tmp)
    after = snapshot(out)
    changed = {k for k in before if before[k] != after[k]}
    want = {"months/1997-12.nc", "stations/1234.nc", "files.json"}
    if export_excel.available():
        want.add("stations/1234.xlsx")
    assert changed <= want and want - {"files.json"} <= changed


def test_years(made):
    tmp, out = made
    run(tmp, (1996, 1996))
    assert sorted({p.stem[:4] for p in (out / "months").glob("*.nc")}) == ["1996"]
    index = json.loads((out / "files.json").read_text(encoding="utf-8"))
    assert sorted(index["months"]) == sorted(p.stem for p in (out / "months").glob("*.nc"))
    assert index["stations"]["1234"]["last"] == "1996-07-01T01:00"
    assert index["months"]["1996-02"]["elements"] == {"temp": 2}
    assert index["months"]["1996-02"]["bytes"] == (out / "months" / "1996-02.nc").stat().st_size


def test_excel(made):
    openpyxl = pytest.importorskip("openpyxl")
    if not export_excel.available():
        pytest.skip("officework 0.23.0 以上と polars が要る")
    _, out = made
    wb = openpyxl.load_workbook(out / "stations" / "1234.xlsx")
    assert wb.sheetnames == ["説明", "気温 1996", "降水量 1997", "風速 1997", "風向 1997"]
    about = "\n".join(c.value for c in wb["説明"]["A"])
    assert "=山（地点番号 1234）" in about and "翌日の 0 時" in about
    ws = wb["気温 1996"]
    assert [c.value for c in ws[1]] == ["月", "日"] + [f"{h}時" for h in range(1, 25)]
    assert ws.max_row == 367 and ws.freeze_panes == "C2"
    row = 1 + 31 + 29                                           # 2 月 29 日
    assert (ws.cell(row, 1).value, ws.cell(row, 2).value) == (2, 29)
    assert ws.cell(row, 2 + 12).value == -0.4 and ws.cell(row, 2 + 12).number_format == "0.0"
    assert ws.cell(row, 2 + 11).value is None
    rain = wb["降水量 1997"]
    last = rain.cell(366, 2 + 23)
    assert last.value == 1.5 and last.font.color.rgb.endswith(export_excel.LOW_COLOR)
    assert not str(rain.cell(2, 3).font.color.rgb if rain.cell(2, 3).font.color else "").endswith(
        export_excel.LOW_COLOR)
    assert wb["風向 1997"].cell(2, 3).value == "南南西"
    values = wb["気温 1996"]
    assert sum(c is not None for r in values.iter_rows(min_row=2, min_col=3, values_only=True) for c in r) == 2


def test_csv_bytes_unchanged(tmp_path):
    """読み込みを関数に切り出す前の export_hourly.py で作った CSV（展開した中身）の指紋。"""
    make_data(tmp_path / "data")
    out = tmp_path / "dist" / "hourly"
    assert ex.export(tmp_path / "data", out, {s["code"]: s["name"] for s in STATIONS}, 1) == 0
    h = hashlib.sha256()
    for p in sorted(out.glob("[0-9]*/*.csv.gz")):
        h.update(p.relative_to(out).as_posix().encode())
        h.update(gzip.decompress(p.read_bytes()))
    assert h.hexdigest() == CSV_SHA256


CSV_SHA256 = "5f8c2c6544da0d6666e35595dd04435b4b65ab9647520fd608f9ca105f7e6252"
