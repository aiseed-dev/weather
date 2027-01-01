# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""風の矢印は、値を読んだ格子点から出る。"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from aiseed_weather.figures.wind_chart import _draw_arrows


def test_arrow_starts_on_its_grid_point():
    u = np.zeros((100, 100), np.float32)
    v = np.zeros_like(u)
    u[40, 60] = 10.0                 # 西風 1 点だけ（格子の刻み 20 の点）
    img = Image.new("RGB", (100, 100))

    _draw_arrows(ImageDraw.Draw(img), u, v, 20, 20, 1.0)

    ys, xs = np.nonzero(np.asarray(img)[..., 0])
    assert xs.min() == 60            # 矢の根元
    assert xs.max() == 70            # 10 m/s → 10 画素先
    assert np.bincount(ys).argmax() == 40   # 軸の行
