# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""WeatherStatic/export_excel.py: 配る Excel を読み直して、値・文字・色が元と合うこと。

officework（0.23.0 以上）か openpyxl が無い環境では飛ばす。"""

import json
import sys
from datetime import date
from pathlib import Path

import netCDF4
import numpy as np
import pytest

openpyxl = pytest.importorskip("openpyxl")        # 書いた物は officework ではない物で読み直す

SITE = Path(__file__).resolve().parents[1] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import export_excel as ex  # noqa: E402

if not ex.available():
    pytest.skip("officework 0.23.0 以上と polars が要る", allow_module_level=True)

FILL = -32768
ELS = ("tmax", "tmin", "tavg", "precip", "sun")


def make_nc(path: Path, codes, names, first: date, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = len(data["tmax"][0])
    with netCDF4.Dataset(path, "w") as ds:
        ds.createDimension("station", len(codes))
        ds.createDimension("time", n)
        ds.createVariable("station_code", "i4", ("station",))[:] = np.array(codes)
        ds.createVariable("station_name", str, ("station",))[:] = np.array(names, dtype=object)
        t = ds.createVariable("time", "i4", ("time",))
        t[:] = np.arange(n) + (first - ex.EPOCH).days
        for name in ELS:
            for key, typ, fill, default in ((name, "i2", FILL, FILL), (name + "_q", "i1", -1, -1)):
                if key == "sun_q":
                    continue
                v = ds.createVariable(key, typ, ("station", "time"), fill_value=fill)
                v.set_auto_maskandscale(False)
                v[:] = np.array(data.get(key, [[default] * n] * len(codes)))


def make_base(base: Path, tmax=391) -> None:
    daily = base / "dist" / "daily"
    x = FILL
    # 1879-12-31 と 1880-01-01（1900 年より前）。地点 1 の 2 日目は値が無い
    two = {"tmax": [[tmax, 123], [-5, x]], "tmax_q": [[8, 4], [8, -1]],
           "precip": [[0, 15], [x, x]], "precip_q": [[8, 8], [-1, -1]]}
    make_nc(daily / "years/1880.nc", [47662, 91], ["東京", "=歌登"], date(1880, 1, 31), two)
    for i, (code, name) in enumerate(((47662, "東京"), (91, "=歌登"))):
        make_nc(daily / f"stations/{code}.nc", [code], [name], date(1880, 1, 31),
                {k: v[i:i + 1] for k, v in two.items()})
    (daily / "stations.json").write_text(json.dumps({"stations": [
        {"code": 47662, "prec_no": 44, "pref": "東京都"}, {"code": 91, "prec_no": 44}]}), "utf-8")
    (daily / "manifest.json").write_text(json.dumps({
        "coverage": "1880-01-31..1880-02-01",
        "years": [{"path": "years/1880.nc", "year": 1880}],
        "stations": [{"path": f"stations/{c}.nc", "code": c} for c in (47662, 91)]}), "utf-8")
    master = base / "master" / "normals"
    master.mkdir(parents=True, exist_ok=True)
    (master / "47662.json").write_text(json.dumps({
        "name": "東京", "monthly": {"tavg": [54] + [None] * 11, "precip": [597] * 12},
        "daily": {"1": {"tmin": [20] * 31}}}), "utf-8")
    st = base / "dist" / "stations"
    st.mkdir(parents=True, exist_ok=True)
    (st / "stations.json").write_text(json.dumps({"stations": [
        {"station_code": 47662, "amedas": "44132", "name": "東京", "lat": 35.69, "active": True,
         "first": "1875-06-01", "has_normals": False}]}), "utf-8")


def cells(ws):
    return [[c.value for c in row] for row in ws.iter_rows()]


def books(base: Path) -> list[Path]:
    return sorted((base / "dist").rglob("*.xlsx"))


def test_books_hold_the_values_of_the_sources(tmp_path):
    make_base(tmp_path)
    assert ex.export(tmp_path, 60) == 0 and not ex.pending(tmp_path)
    daily = tmp_path / "dist" / "daily"

    wb = openpyxl.load_workbook(daily / "months/1880-01.xlsx")
    assert wb.sheetnames == ["説明", "最高気温", "降水量"]          # 値の無いシートは作らない
    ws = wb["最高気温"]
    assert ws.tables and cells(ws) == [["地点番号", "府県・地方", "地点", "31日"],
                         [47662, "東京都", "東京", 39.1], [91, "東京都", "=歌登", -0.5]]
    assert ws["C3"].data_type == "s" and ws["D2"].data_type == "n"  # 名前は式にしない
    assert ws.freeze_panes == "D2"
    feb = openpyxl.load_workbook(daily / "months/1880-02.xlsx")["最高気温"]
    assert feb["D2"].value == 12.3 and feb["D2"].font.color.rgb.endswith("C00000")   # 品質 4
    assert ws["D2"].font.color is None or not str(ws["D2"].font.color.rgb).endswith("C00000")

    # 地点の本は前の月の終わりまで（データは 2 月 1 日まで → 1 月 31 日まで）
    wb = openpyxl.load_workbook(daily / "stations/47662.xlsx")
    assert cells(wb["日別"]) == [["年", "月", "日", "最高気温(℃)", "降水量(mm)"], [1880, 1, 31, 39.1, 0]]
    assert wb.sheetnames == ["説明", "日別"] and wb["日別"].freeze_panes == "D2"
    about = "\n".join(str(r[0]) for r in cells(wb["説明"]))
    for word in ("1880-01-31 から 1880-01-31 まで", "0 ではありません", "4 以下", "気象庁", "加工"):
        assert word in about

    wb = openpyxl.load_workbook(tmp_path / "dist/normals/normals.xlsx")
    assert wb.sheetnames == ["説明", "月別", "日別"]
    assert cells(wb["月別"])[0] == ["地点番号", "地点", "月", "最高気温(℃)", "最低気温(℃)", "平均気温(℃)",
                                  "降水量(mm)", "日照時間(時間)"]
    assert cells(wb["月別"])[1] == [47662, "東京", 1, None, None, 5.4, 59.7, None]
    assert cells(wb["日別"])[1] == [47662, "東京", 1, 1, None, 2.0, None, None, None]

    wb = openpyxl.load_workbook(tmp_path / "dist/stations/stations.xlsx")
    head, row = cells(wb["観測所"])
    got = dict(zip(head, row))
    assert got["地点"] == "東京" and got["アメダス番号"] == "44132" and got["緯度(度)"] == 35.69
    assert got["観測中"] == "○" and got["平年値"] is None and got["日別値の最初の日"] == "1875-06-01"


def test_same_bytes_and_only_changed_books(tmp_path):
    make_base(tmp_path)
    ex.export(tmp_path, 60)
    first = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in books(tmp_path)}
    assert len(first) == 6
    (tmp_path / "dist/daily" / ex.STATE_NAME).unlink()          # 控えを失って作り直しても同じバイト列
    ex.export(tmp_path, 60)
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in books(tmp_path)} == first

    make_base(tmp_path, tmax=392)                               # 東京の 1 月だけ変わる
    (tmp_path / "dist/daily/manifest.json").touch()
    ex.export(tmp_path, 60)
    assert {p.relative_to(tmp_path / "dist").as_posix() for p, (b, _) in first.items()
            if p.read_bytes() != b} == {"daily/months/1880-01.xlsx", "daily/stations/47662.xlsx"}


def test_budget_resumes(tmp_path):
    make_base(tmp_path)
    assert ex.export(tmp_path, 0) == 3 and ex.pending(tmp_path)
    assert ex.export(tmp_path, 60) == 0 and not ex.pending(tmp_path)


def test_cutoff_is_the_end_of_the_last_full_month():
    assert ex.cutoff_of("1880-01-01..2026-10-15") == date(2026, 9, 30)
    assert ex.cutoff_of("1880-01-01..2026-09-30") == date(2026, 9, 30)
    assert ex.cutoff_of("1880-01-01..2026-01-01") == date(2025, 12, 31)
