# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""netcdf_io: nc4rs と netCDF4 の使い分けと、たがいに読めること。

nc4rs の無い環境（公開サーバー）でも落ちないことと、有る環境で書いた物が
netCDF4（C の libnetcdf）から同じに見えることを確かめる。
"""

import sys

import numpy as np
import pytest
import xarray as xr

from aiseed_weather.services import netcdf_io


@pytest.fixture(autouse=True)
def fresh_lookup():
    netcdf_io.nc4rs_module.cache_clear()
    yield
    netcdf_io.nc4rs_module.cache_clear()


def _pack():
    values = np.linspace(250.0, 310.0, 12, dtype=np.float32).reshape(3, 4)
    values[0, 0] = np.nan
    ds = xr.Dataset(
        {"t2m": (("latitude", "longitude"), values, {"units": "K"})},
        coords={"latitude": [1.0, 0.0, -1.0], "longitude": [0.0, 1.0, 2.0, 3.0]},
        attrs={"source": "test", "step_hours": 24},
    )
    enc = {"t2m": {"dtype": "int16", "scale_factor": 0.01, "add_offset": 280.0,
                   "_FillValue": np.int16(-32767), "zlib": True, "complevel": 4,
                   "shuffle": True}}
    return ds, enc


def _layout(path):
    """netCDF4 から見た形。変数の並び順も比べる。"""
    import netCDF4

    out = {}
    with netCDF4.Dataset(path) as ds:
        out["dims"] = [(n, len(d), d.isunlimited()) for n, d in ds.dimensions.items()]
        out["order"] = list(ds.variables)
        out["attrs"] = {k: ds.getncattr(k) for k in ds.ncattrs()}
        for name, v in ds.variables.items():
            v.set_auto_maskandscale(False)
            out[name] = (v.dtype, v.dimensions, v.chunking(), v.filters(),
                         {k: repr(v.getncattr(k)) for k in v.ncattrs()}, v[...].tobytes())
    return out


def test_without_nc4rs_everything_goes_through_netcdf4(tmp_path, monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "nc4rs", None)      # import が ImportError になる
    ds, enc = _pack()
    with caplog.at_level("INFO", logger=netcdf_io.__name__):
        netcdf_io.write_pack(ds, tmp_path / "p.nc", enc)
        netcdf_io.write_cache(ds, tmp_path / "c.nc")
        assert netcdf_io.xarray_engine() is None
        with netcdf_io.open_file(tmp_path / "p.nc") as f:
            assert f.dimensions["latitude"].size == 3
    assert len(caplog.records) == 1                      # 知らせは 1 回だけ


def test_nc4rs_and_netcdf4_read_each_other(tmp_path):
    pytest.importorskip("nc4rs")
    ds, enc = _pack()
    ds.to_netcdf(tmp_path / "c.nc", format="NETCDF4", encoding=enc)
    netcdf_io.write_cache(ds, tmp_path / "r.nc")
    for name, engine in (("c.nc", "nc4rs"), ("r.nc", "netcdf4")):
        with xr.open_dataset(tmp_path / name, engine=engine) as got:
            np.testing.assert_allclose(got.t2m, ds.t2m, atol=0.01)
            assert got.attrs["step_hours"] == 24


def test_pack_written_with_nc4rs_looks_the_same_to_netcdf4(tmp_path, monkeypatch):
    nc4rs = pytest.importorskip("nc4rs", minversion="0.1.1")
    ds, enc = _pack()
    ds["a10"] = ds["t2m"] * 2                            # 名前の順と作った順が違う並び
    enc["a10"] = {**enc["t2m"], "add_offset": 560.0}
    with monkeypatch.context() as m:
        m.setattr(nc4rs, "__version__", "0.1.0")         # 古い版では netCDF4 で書く
        netcdf_io.write_pack(ds, tmp_path / "a.nc", enc)
    netcdf_io.write_pack(ds, tmp_path / "b.nc", enc)
    assert _layout(tmp_path / "a.nc") == _layout(tmp_path / "b.nc")
    netcdf_io.write_pack(ds, tmp_path / "b2.nc", enc)
    assert (tmp_path / "b.nc").read_bytes() == (tmp_path / "b2.nc").read_bytes()
