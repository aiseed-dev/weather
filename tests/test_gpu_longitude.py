# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""動く地図が読む格子は、どのファイルでも左端が経度 0 度。

ECMWF の GRIB は左端が経度 180 度なので、そのまま読むと地球の反対側の値になる。
"""

from __future__ import annotations

import numpy as np
import pytest

from aiseed_weather.services import gpu_frames as g

NEED = ("2t", "heightAboveGround", 2)


def longitudes(first: float) -> np.ndarray:
    return (first + np.arange(g.N_LON) * g.RES) % 360.0


@pytest.mark.parametrize("first", [0.0, 180.0])
def test_grib_columns_start_at_greenwich(tmp_path, first):
    eccodes = pytest.importorskip("eccodes")
    path = tmp_path / "24h.grib2"
    h = eccodes.codes_grib_new_from_samples("regular_ll_sfc_grib2")
    for key, val in (("Ni", g.N_LON), ("Nj", g.N_LAT),
                     ("latitudeOfFirstGridPointInDegrees", 90.0),
                     ("longitudeOfFirstGridPointInDegrees", first),
                     ("latitudeOfLastGridPointInDegrees", -90.0),
                     ("longitudeOfLastGridPointInDegrees", (first - g.RES) % 360.0),
                     ("iDirectionIncrementInDegrees", g.RES),
                     ("jDirectionIncrementInDegrees", g.RES),
                     ("typeOfLevel", NEED[1]), ("level", NEED[2]), ("paramId", 167)):
        eccodes.codes_set(h, key, val)
    eccodes.codes_set(h, "bitsPerValue", 24)
    eccodes.codes_set_values(h, np.tile(longitudes(first), (g.N_LAT, 1)).ravel())
    with path.open("wb") as f:
        eccodes.codes_write(h, f)
    eccodes.codes_release(h)

    got = g.read_needs({"sfc": path}, {NEED})[NEED]

    assert np.allclose(got[100], longitudes(0.0), atol=0.01)


@pytest.mark.parametrize("first", [0.0, -180.0])
def test_pack_columns_start_at_greenwich(tmp_path, monkeypatch, first):
    xr = pytest.importorskip("xarray")
    from aiseed_weather.services import forecast_service

    lons = first + np.arange(g.N_LON) * g.RES
    ds = xr.Dataset(
        {"t2m": (("latitude", "longitude"), np.tile(lons % 360.0, (g.N_LAT, 1)))},
        coords={"latitude": np.linspace(90, -90, g.N_LAT), "longitude": lons},
    )
    monkeypatch.setattr(forecast_service, "decode_kind", lambda path, kind: ds)

    got = g.read_needs({"sfc": tmp_path / "024h-sfc-core.nc"}, {NEED})[NEED]

    assert np.allclose(got[100], longitudes(0.0))
