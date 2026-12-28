# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""WeatherStatic/export_months.py: 月ごとの NetCDF は年のファイルと同じ中身で、変わった月だけ書く。"""

import json
import os
import sys
from datetime import date
from pathlib import Path

import netCDF4
import numpy as np
import pytest

SITE = Path(__file__).resolve().parents[2] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import export_months as em  # noqa: E402

FILL = -32768
D0 = (date(2024, 1, 1) - em.EPOCH).days
NAMES = ("tmax", "tmin", "tavg", "precip", "sun")


def make_year(path: Path, n_day: int) -> None:
    """export_dist.py と同じ形の小さな年の NetCDF。地点 0 は毎日、地点 1 は 2 月の降水量だけ。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with netCDF4.Dataset(path, "w") as ds:
        ds.title = "Daily surface observations in Japan 2024"
        ds.attribution = "出典"
        ds.license = "条件"
        ds.time_coverage = "x"
        ds.createDimension("station", 2)
        ds.createDimension("time", n_day)
        ds.createVariable("station_code", "i4", ("station",))[:] = np.array([91, 47662])
        ds.createVariable("station_name", str, ("station",))[:] = np.array(["歌登", "東京"], dtype=object)
        v = ds.createVariable("lat", "f4", ("station",), fill_value=np.float32(np.nan))
        v.units = "degrees_north"
        v[:] = [44.0, np.nan]
        v = ds.createVariable("time", "i4", ("time",))
        v.units = "days since 1870-01-01"
        v[:] = np.arange(D0, D0 + n_day)
        for name in NAMES:
            a = np.full((2, n_day), FILL, dtype=np.int16)
            if name in ("tmax", "precip"):
                a[0] = np.arange(n_day)
            if name == "precip":
                a[1, 31:40] = 5
            var = ds.createVariable(name, "i2", ("station", "time"), fill_value=FILL, zlib=True,
                                    complevel=5, shuffle=True, chunksizes=(2, min(366, n_day)))
            var.set_auto_maskandscale(False)
            var.scale_factor = 0.1
            var.units = "degC"
            var[:] = a


def make_dist(out: Path, n_day=70) -> None:
    make_year(out / "years" / "2024.nc", n_day)
    (out / "manifest.json").write_text(json.dumps(
        {"years": [{"path": "years/2024.nc", "year": 2024}]}), "utf-8")


def dump(path: Path):
    """属性・型・圧縮・生の値を、比べられる形にする。"""
    with netCDF4.Dataset(path) as ds:
        ds.set_auto_maskandscale(False)
        return ({k: ds.getncattr(k) for k in ds.ncattrs()},
                {n: (v.dtype, v.dimensions, {k: str(v.getncattr(k)) for k in v.ncattrs()},
                     v.filters(), v[:]) for n, v in ds.variables.items()})


def month_files(out: Path) -> list[Path]:
    return sorted((out / "months").glob("*.nc"))


def test_months_concatenate_back_to_the_year(tmp_path):
    make_dist(tmp_path)
    assert em.export(tmp_path, 60) == 0
    assert [p.name for p in month_files(tmp_path)] == ["2024-01.nc", "2024-02.nc", "2024-03.nc"]
    y_attrs, y_vars = dump(tmp_path / "years/2024.nc")
    parts = [dump(p) for p in month_files(tmp_path)]
    for attrs, variables in parts:
        assert {k for k in y_attrs if y_attrs[k] != attrs[k]} == {"title", "time_coverage"}
        assert list(variables) == list(y_vars)
        for name, v in variables.items():
            assert v[:4] == y_vars[name][:4], name
    for name, (_, dims, _, _, data) in y_vars.items():
        got = [v[name][4] for _, v in parts]
        if "time" in dims:
            np.testing.assert_array_equal(np.concatenate(got, axis=dims.index("time")), data)
        else:
            for g in got:
                np.testing.assert_array_equal(g, data)
    assert parts[1][0]["time_coverage"] == "2024-02-01..2024-02-29"
    assert parts[1][0]["title"] == "Daily surface observations in Japan 2024-02"

    ix = json.loads((tmp_path / "months/index.json").read_text("utf-8"))
    assert ix["months"]["2024-01"]["elements"] == {"tmax": 1, "tmin": 0, "tavg": 0, "precip": 1, "sun": 0}
    assert ix["months"]["2024-02"]["elements"]["precip"] == 2
    assert ix["months"]["2024-02"]["bytes"] == (tmp_path / "months/2024-02.nc").stat().st_size
    assert ix["years"]["2024"]["elements"]["precip"] == 2


def test_xarray_joins_the_months_into_the_year(tmp_path):
    xr = pytest.importorskip("xarray")
    make_dist(tmp_path)
    em.export(tmp_path, 60)
    months = [xr.load_dataset(p) for p in month_files(tmp_path)]
    want = xr.load_dataset(tmp_path / "years/2024.nc")
    got = xr.concat(months, dim="time", data_vars="minimal", coords="minimal", compat="override")
    xr.testing.assert_equal(got, want)
    try:                                    # open_mfdataset は dask がある所だけで確かめられる
        import dask  # noqa: F401
    except ImportError:
        return
    with xr.open_mfdataset(month_files(tmp_path), data_vars="minimal", coords="minimal",
                           compat="override") as ds:
        xr.testing.assert_equal(ds.load(), want)


def test_second_run_writes_nothing_and_one_new_day_changes_one_month(tmp_path):
    make_dist(tmp_path)
    em.export(tmp_path, 60)
    files = month_files(tmp_path) + [tmp_path / "months/index.json"]
    first = {p: p.read_bytes() for p in files}
    stamps = {p: p.stat().st_mtime_ns for p in files}
    assert not em.pending(tmp_path)

    (tmp_path / em.STATE_NAME).unlink()                     # 控えを失って作り直しても同じバイト列
    em.export(tmp_path, 60)
    assert {p: p.stat().st_mtime_ns for p in files} == stamps
    os.utime(tmp_path / "years/2024.nc", ns=(1, 1))         # 時刻だけ変わっても書かない
    (tmp_path / "manifest.json").touch()
    assert em.pending(tmp_path)
    em.export(tmp_path, 60)
    assert {p: p.stat().st_mtime_ns for p in files} == stamps

    make_dist(tmp_path, n_day=71)                           # 1 日足す
    em.export(tmp_path, 60)
    changed = {p.name for p in files if p.read_bytes() != first[p]}
    assert changed - {"index.json"} == {"2024-03.nc"}
    assert month_files(tmp_path) == files[:-1]


def test_empty_month_is_not_made_and_budget_resumes(tmp_path):
    make_dist(tmp_path)
    assert em.export(tmp_path, 0) == 1 and em.pending(tmp_path)
    assert em.export(tmp_path, 60) == 0 and not em.pending(tmp_path)
    (tmp_path / "months/2024-02.nc").unlink()               # 無くなった月は作り直す
    (tmp_path / "manifest.json").touch()
    em.export(tmp_path, 60)
    assert (tmp_path / "months/2024-02.nc").is_file()
    (tmp_path / "manifest.json").write_text(json.dumps({"years": []}), "utf-8")
    em.export(tmp_path, 60)
    assert not month_files(tmp_path)
