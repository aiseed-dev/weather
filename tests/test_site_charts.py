# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""サイトの数値予報の地図（tools/publish_site_charts.py）。通信はしない。"""

import ast
import fcntl
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from aiseed_weather.figures._scalar_chart import CONFIGS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import publish_site_charts as psc  # noqa: E402
from aiseed_weather.figures import _chart_specs  # noqa: E402
from aiseed_weather.figures._basemap import SEA_RGB, coastline_mask  # noqa: E402
from aiseed_weather.figures._palette import build_continuous_lut  # noqa: E402

RUN_A = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
RUN_B = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
BY_KEY = {p.key: p for p in psc.PRODUCTS}
LATS = 90.0 - 0.25 * np.arange(721)
LONS = -180.0 + 0.25 * np.arange(1440)
NEEDS_FONT = pytest.mark.skipif(not any(p and Path(p).is_file() for p in psc.FONT_PATHS),
                                reason="日本語フォントが無い")


def fields(**over):
    """全球の格子。緯度と経度で値が変わる（置き場所の間違いが分かるように）。"""
    lat, lon = np.meshgrid(LATS, LONS, indexing="ij")
    lat, lon = lat.astype(np.float32), lon.astype(np.float32)
    temp = 273.15 + (lat - 30) * 0.6 + lon * 0.05
    out = {
        ("msl", None): 101300.0 + lat * 30,
        ("tp", None): np.where(lon > 140, 0.005, 0.0).astype(np.float32),
        ("2t", None): temp,
        ("10u", None): 3.0 + lat * 0.2, ("10v", None): np.full_like(lat, 4.0),
        ("t", 925): temp, ("t", 850): temp, ("t", 500): temp,
        ("u", 300): lat, ("v", 300): lon * 0.1,
        ("u", 500): lat * 0.5, ("v", 500): lon * 0.1,
    }
    out.update(over)
    return out


def test_steps_match_publisher():
    tree = ast.parse((ROOT / "tools" / "publish_forecast.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "ALL_STEPS")
    assert eval(compile(ast.Expression(node.value), "", "eval")) == psc.ALL_STEPS


def test_only_japan_deterministic_products():
    assert [p.key for p in psc.PRODUCTS] == [
        "msl-precip", "t2m", "t850", "t500", "t925", "wind10m", "wind300", "wind500",
        "t500-polar", "t850-polar"]


def test_no_smoothing_and_app_spec_untouched(monkeypatch):
    assert psc.ISOBARS.smooth_sigma == 0.0
    assert _chart_specs.MSL.isolines.smooth_sigma == 3.0       # アプリの図はそのまま
    assert _chart_specs.MSL.isolines.thin_interval == 2.0
    assert not hasattr(psc, "gaussian_filter")
    # 等値線に渡るのは格子の値そのもの
    seen = []
    real = psc.contourpy.contour_generator
    monkeypatch.setattr(psc.contourpy, "contour_generator",
                        lambda **kw: seen.append(kw["z"]) or real(**kw))
    f = fields()
    psc.render_map(BY_KEY["msl-precip"], f, None, 3)
    np.testing.assert_array_equal(seen[0], f[("msl", None)][psc.JAPAN_ROWS, psc.JAPAN_COLS] / 100.0)


def sea_points(step=17):
    """海岸線から離れた格子 (j, i) と、その中心の画素。"""
    coast = psc._japan_mask(coastline_mask("japan"), (723, 960))
    for j in range(5, 236, step):
        for i in range(5, 315, step):
            x, y = i * 3 + 1, j * 3 + 1
            if not coast[y - 2:y + 3, x - 2:x + 3].any():
                yield j, i, x, y


def test_t850_pixels_are_grid_values():
    f = fields()
    img = np.array(psc.render_map(BY_KEY["t850"], f, None, 24))
    grid = f[("t", 850)][psc.JAPAN_ROWS, psc.JAPAN_COLS] - 273.15
    checked = 0
    for j, i, x, y in sea_points():
        if abs(grid[j, i]) < 1.5:          # 0℃の線の近く
            continue
        expected = psc.shade(BY_KEY["t850"], grid[j:j + 1, i:i + 1], None)[0, 0]
        assert tuple(img[y, x]) == tuple(expected)
        checked += 1
    assert checked > 50


def test_upscale_is_nearest():
    """拡大で中間の色ができない（格子より細かい値を作らない）。"""
    f = fields()
    p = BY_KEY["t500"]
    img = np.array(psc.render_map(p, f, None, 24))
    grid = f[("t", 500)][psc.JAPAN_ROWS, psc.JAPAN_COLS] - 273.15
    allowed = {tuple(c) for c in psc.shade(p, grid, None).reshape(-1, 3)}
    allowed |= {(5, 5, 8), psc.INK}
    assert {tuple(c) for c in img.reshape(-1, 3)} <= allowed


def test_precip_is_period_difference():
    f = fields()
    f[("tp", None)] = np.full((721, 1440), 0.030, dtype=np.float32)
    prev = np.full((721, 1440), 0.023, dtype=np.float32)
    f[("msl", None)] = np.full((721, 1440), 101300.0, dtype=np.float32)   # 等圧線を出さない
    img = np.array(psc.render_map(BY_KEY["msl-precip"], f, prev, 6))
    lut = build_continuous_lut(psc.TP.anchors, psc.TP.vmin, psc.TP.vmax)
    color = lut[int(7.0 / 30.0 * 255)]
    blended = (np.array(SEA_RGB, np.float32) * 0.2 + color.astype(np.float32) * 0.8).astype(np.uint8)
    j, i, x, y = next(p for p in sea_points() if p[1] > 250)
    assert np.abs(img[y, x].astype(int) - blended.astype(int)).max() <= 2


def test_wind_speed_color_and_arrow_on_grid_point():
    f = fields()
    p = BY_KEY["wind10m"]
    img = np.array(psc.render_map(p, f, None, 24))
    u = f[("10u", None)][psc.JAPAN_ROWS, psc.JAPAN_COLS]
    speed = np.hypot(u, 4.0)
    half = psc.ARROW_EVERY // 2
    for j, i, x, y in sea_points():
        if (j - half) % psc.ARROW_EVERY < 6 or (i - half) % psc.ARROW_EVERY < 6:
            continue
        # 矢印の無い所は風速の色
        if tuple(img[y, x]) not in (psc.INK, psc.PAPER):
            assert tuple(img[y, x]) == tuple(psc.shade(p, speed[j:j + 1, i:i + 1], None)[0, 0])
    # 矢印は格子点の上を通る
    on = [tuple(img[j * 3 + 1, i * 3 + 1]) for j in range(half, 241, psc.ARROW_EVERY)
          for i in range(half, 320, psc.ARROW_EVERY)]
    assert sum(c in (psc.INK, psc.PAPER) for c in on) > 0.9 * len(on)


@pytest.mark.parametrize("lat,lon", [(60, 135), (60, 0), (50, 90), (45, -100), (70, -170)])
def test_polar_places_values_at_the_right_longitude(lat, lon):
    f = fields()
    field = f[("t", 500)] - 273.15
    polar = psc.map_grid(field, True)
    r = (90 - lat) / 60 * 399.5
    x = round(399.5 - r * math.sin(math.radians(lon)))
    y = round(399.5 - r * math.cos(math.radians(lon)))
    want = (lat - 30) * 0.6 + lon * 0.05
    assert abs(polar[y, x] - want) < 0.3
    assert set(np.unique(polar)) <= set(np.unique(field))      # 最近傍: 値を作らない


def test_decode_order_and_values():
    eccodes = pytest.importorskip("eccodes")
    gid = eccodes.codes_grib_new_from_samples("regular_ll_sfc_grib2")
    try:
        for k, v in {"Ni": 1440, "Nj": 721, "latitudeOfFirstGridPointInDegrees": 90,
                     "latitudeOfLastGridPointInDegrees": -90, "longitudeOfFirstGridPointInDegrees": 180,
                     "longitudeOfLastGridPointInDegrees": 179.75, "iDirectionIncrementInDegrees": 0.25,
                     "jDirectionIncrementInDegrees": 0.25}.items():
            eccodes.codes_set(gid, k, v)
        eccodes.codes_set(gid, "bitsPerValue", 16)
        want = np.tile(LONS.astype(np.float32), (721, 1))
        eccodes.codes_set_values(gid, want.ravel().astype(float))
        message = eccodes.codes_get_message(gid)
    finally:
        eccodes.codes_release(gid)
    assert np.abs(psc.decode(message) - want).max() < 0.01


def index_text():
    rows, offset = [], 0
    extra = [("sp", "sfc", None), ("tcc", "sfc", None), ("t", "pl", 700), ("u", "pl", 850), ("gh", "pl", 500)]
    wanted = [(p, "pl" if lv else "sfc", lv) for p, lv in psc.WANT]
    for param, levtype, level in extra + wanted:
        row = {"param": param, "levtype": levtype, "_offset": offset, "_length": 10}
        if level:
            row["levelist"] = str(level)
        rows.append(json.dumps(row))
        offset += 10
    return "\n".join(rows) + "\n"


def test_fetches_only_needed_ranges(monkeypatch):
    calls = []

    def fake(url, rng=None):
        calls.append((url, rng))
        return index_text().encode() if url.endswith(".index") else b"x" * (rng[1] - rng[0] + 1)

    monkeypatch.setattr(psc, "http_get", fake)
    monkeypatch.setattr(psc, "decode", lambda b: b)
    got = psc.Fetcher(RUN_B, delay=0).step(24)
    assert set(got) == set(psc.WANT)
    assert calls[0][0].endswith("20261231120000-24h-oper-fc.index")
    ranged = calls[1:]
    assert len(ranged) == len(psc.WANT) and all(r for _, r in ranged)     # 全体の GET は無い
    assert sorted(r for _, r in ranged) == [(50 + 10 * k, 59 + 10 * k) for k in range(len(psc.WANT))]


def test_index_missing_element_is_an_error():
    with pytest.raises(KeyError):
        psc.select_ranges('{"param":"msl","levtype":"sfc","_offset":0,"_length":1}')


# ---------------------------------------------------------------- 公開の順と失敗

@pytest.fixture
def fake_source(monkeypatch):
    state = {"fail": set(), "fetched": []}

    def step(self, s, want=psc.WANT):
        state["fetched"].append((f"{self.run:%Y%m%d%H}", s))
        if s in state["fail"]:
            raise OSError("つながらない")
        return {k: np.zeros((1, 1), np.float32) for k in want}

    monkeypatch.setattr(psc.Fetcher, "step", step)
    from PIL import Image
    monkeypatch.setattr(psc, "render", lambda *a: Image.new("RGB", (4, 4), "white"))
    return state


def latest_dir(out):
    return json.loads((out / "latest.json").read_text(encoding="utf-8"))["dir"]


def test_latest_is_replaced_last(tmp_path, monkeypatch, fake_source):
    out, work = tmp_path / "out", tmp_path / "work"
    real = psc.write_latest

    def checked(o, run, steps):
        for s in steps:
            for p in psc.PRODUCTS:
                assert psc.image_path(o / f"{run:%Y%m%d%H}", p.key, s).is_file()
        real(o, run, steps)

    monkeypatch.setattr(psc, "write_latest", checked)
    assert psc.publish(out, work, run=RUN_A, steps=[0, 3], delay=0) == 0
    assert latest_dir(out) == "2026123100"
    assert not (work / "2026123100").exists()


def test_failure_keeps_previous_run_and_resumes(tmp_path, fake_source):
    out, work = tmp_path / "out", tmp_path / "work"
    assert psc.publish(out, work, run=RUN_A, steps=[0, 3, 6], delay=0) == 0
    before = (out / "latest.json").read_bytes()

    fake_source["fail"] = {3}
    assert psc.publish(out, work, run=RUN_B, steps=[0, 3, 6], delay=0) == 1
    assert (out / "latest.json").read_bytes() == before
    assert not (out / "2026123112").exists()                 # 作りかけは公開の置き場所に出ない
    assert (out / "2026123100" / "t850" / "003.webp").is_file()

    fake_source["fail"] = set()
    fake_source["fetched"].clear()
    assert psc.publish(out, work, run=RUN_B, steps=[0, 3, 6], delay=0) == 0
    assert latest_dir(out) == "2026123112"
    # 足りない分だけ（+6h は +3h との降水量の差が要るので、一緒に足りなくなる）
    assert [s for _, s in fake_source["fetched"]] == [3, 6]
    assert (out / "2026123100").is_dir()                     # 1 つ前は残す


def test_same_run_is_not_fetched_twice(tmp_path, fake_source):
    out, work = tmp_path / "out", tmp_path / "work"
    assert psc.publish(out, work, run=RUN_A, steps=[0], delay=0) == 0
    fake_source["fetched"].clear()
    assert psc.publish(out, work, run=RUN_A, steps=[0], delay=0) == 0
    assert fake_source["fetched"] == []


def test_second_instance_does_nothing(tmp_path, fake_source):
    out, work = tmp_path / "out", tmp_path / "work"
    work.mkdir()
    with (work / "lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert psc.publish(out, work, run=RUN_A, steps=[0], delay=0) == 0
    assert fake_source["fetched"] == [] and not (out / "latest.json").exists()


@NEEDS_FONT
def test_image_size_is_the_same_for_every_product():
    f = fields()
    sizes = {psc.render(p, f, None, RUN_B, 3).size for p in psc.PRODUCTS}
    assert sizes == {(psc.CANVAS_W, psc.CANVAS_H)} == {(960, 1250)}


def test_period_is_written():
    assert "前3時間" in psc.caption(BY_KEY["msl-precip"], RUN_B, 24)[0]
    title, target, init = psc.caption(BY_KEY["msl-precip"], RUN_B, 150)
    assert "前6時間" in title and "〜" in target and "2026年12月31日" in init


@NEEDS_FONT
def test_app_figures_are_unchanged():
    """サイトの図を描いた後も、アプリの描き方は同じ。"""
    import xarray as xr

    from aiseed_weather.figures.regions import JAPAN
    from aiseed_weather.figures.render_pool import render_dataset

    f = fields()
    coords = {"latitude": LATS, "longitude": LONS}
    ds = xr.Dataset({"msl": (("latitude", "longitude"), f[("msl", None)]),
                     "tp": (("latitude", "longitude"), f[("tp", None)])}, coords=coords)
    before = [render_dataset(ds, JAPAN, "x", k) for k in ("msl", "tp")]
    psc.render(BY_KEY["msl-precip"], f, None, RUN_B, 3)
    assert [render_dataset(ds, JAPAN, "x", k) for k in ("msl", "tp")] == before


def test_500hpa_colours_tell_the_cold_apart():
    """−56〜8℃ は 4 度ごとに違う色。850hPa はアプリと同じ表のまま。"""
    mids = np.arange(-58.0, 12.0, 4.0, dtype=np.float32)[None, :]
    colours = psc.shade(BY_KEY["t500"], mids, None)[0]
    assert len({tuple(c) for c in colours}) == mids.size == 18
    assert np.array_equal(colours, psc.shade(BY_KEY["t500-polar"], mids, None)[0])
    assert psc.legend_segments(BY_KEY["t500"])[0] == tuple(float(b) for b in range(-56, 12, 4))
    assert psc.temp_scale(850) == (CONFIGS["t850"].bounds, CONFIGS["t850"].palette)
