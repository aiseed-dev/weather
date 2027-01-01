# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""北極・南極の図で、値が正しい経度の場所に出るか。経度をそのまま値にした格子で見る。"""

from __future__ import annotations

import numpy as np
import pytest

from aiseed_weather.figures._fast import _polar_lookups, shade_for_region
from aiseed_weather.figures.regions import ANTARCTIC, ARCTIC

LATS = np.linspace(90.0, -90.0, 721)


def longitude_grid(start: float) -> tuple[np.ndarray, np.ndarray]:
    lons = start + np.arange(1440) * 0.25
    return np.tile(lons % 360.0, (721, 1)).astype(np.float32), lons


def as_rgb(values: np.ndarray) -> np.ndarray:
    return np.repeat(values[..., None], 3, axis=2)


def angle_error(a, b):
    return np.abs((a - b + 180.0) % 360.0 - 180.0)


@pytest.mark.parametrize("start", [0.0, -180.0])
@pytest.mark.parametrize("region", [ARCTIC, ANTARCTIC], ids=lambda r: r.key)
def test_polar_pixels_show_their_own_longitude(region, start):
    grid, lons = longitude_grid(start)
    out = shade_for_region(as_rgb, grid, lons, LATS, region)[..., 0]
    _lat_row, lon_col, valid = _polar_lookups()[region.key]
    # 対応表の列は、経度 0 度から 0.25 度ごと
    assert angle_error(out, lon_col * 0.25)[valid].max() < 0.01


@pytest.mark.parametrize("region, expected_at_top", [(ARCTIC, 0.0), (ANTARCTIC, 180.0)],
                         ids=["arctic", "antarctic"])
def test_polar_top_of_the_disc(region, expected_at_top):
    grid, lons = longitude_grid(-180.0)
    out = shade_for_region(as_rgb, grid, lons, LATS, region)[..., 0]
    size = out.shape[0]
    assert angle_error(out[size // 20, size // 2], expected_at_top) < 1.0
