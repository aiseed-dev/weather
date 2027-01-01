# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""サイトの /forecast/ に載せる数値予報の地図を作る（ECMWF IFS 0.25°、日本周辺 10 製品）。

設計: docs/plans/forecast-map-web.md。publish_charts.py（アプリと同じ描き方、海外向けの組）
とは別の入口にしてある。サイトの図は「格子の値に手を加えない」ことが条件なので、
平滑・拡大の補間・自分で計算した値を持ち込まないように、描くところを分けた。

    python tools/publish_site_charts.py --out ~/wxpub/site-charts

- {out}/latest.json と {out}/{ラン}/{製品}/{ステップ}.webp。{out} の中身がそのまま
  WEATHER_CHARTS_BASE の中身になる。作りかけは {out}-work/ に置き、1 ランがそろって
  から {out}/ へ移して、latest.json を最後に替える。
- ECMWF は .index と Range で使う要素だけを、1 つずつ間をあけて取る。GRIB はディスクに
  置かない。
- 色と線の値は格子の値のまま。単位の換算（K→℃、Pa→hPa、m→mm）、積算の差（期間の
  降水量）、風の速さ √(u²+v²) のほかは何も計算しない。拡大は最近傍だけ。
- 必要なもの: numpy, pillow, contourpy, eccodes と、日本語フォント（fonts-noto-cjk）。
"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import contourpy
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from aiseed_weather.figures._basemap import LAND_RGB, SEA_RGB, coastline_mask, land_mask
from aiseed_weather.figures._chart_specs import MSL, T2M, TP
from aiseed_weather.figures._fast import (
    _polar_lookups, apply_binned_lut, palette_to_lut, source_grid_for_global,
)
from aiseed_weather.figures._palette import build_continuous_lut
from aiseed_weather.figures._scalar_chart import CONFIGS
from aiseed_weather.figures.wind_chart import WIND_BOUNDS_MS, _WIND_LUT

logger = logging.getLogger("publish_site_charts")

# publish_charts.py と同じ名乗り
UA = {"User-Agent": "aiseed-weather-charts (+https://github.com/aiseed-dev/weather)"}
BASE_URL = "https://storage.googleapis.com/ecmwf-open-data"   # 認証の要らない公開の置き場所
# publish_forecast.ALL_STEPS と同じ（xarray を読み込まないために写してある。テストで照合する）
ALL_STEPS = list(range(0, 145, 3)) + list(range(150, 241, 6))

ATTRIBUTION = "ECMWF Open Data（CC BY 4.0）"
NOTICE = ("数値予報モデルの計算結果です。大きな誤差を含むことがあります。",
          "気象庁の予報ではありません。")

# 取る要素: (param, 気圧面 hPa または None)。これ以外は取らない
WANT: tuple = (
    ("msl", None), ("tp", None), ("2t", None), ("10u", None), ("10v", None),
    ("t", 925), ("t", 850), ("t", 500),
    ("u", 300), ("v", 300), ("u", 500), ("v", 500),
)


@dataclass(frozen=True)
class Product:
    key: str
    label: str          # ページのボタン
    title: str          # 図の見出し
    kind: str           # precip / t2m / temp / wind
    level: "int | None" = None
    polar: bool = False


PRODUCTS: tuple = (
    Product("msl-precip", "気圧と降水", "海面気圧と降水量", "precip"),
    Product("t2m", "地上の気温", "地上の気温（高さ2m）", "t2m"),
    Product("t850", "気温 850hPa", "850hPaの気温（上空約1500m）", "temp", 850),
    Product("t500", "気温 500hPa", "500hPaの気温（上空約5500m）", "temp", 500),
    Product("t925", "気温 925hPa", "925hPaの気温（上空約750m）", "temp", 925),
    Product("wind10m", "地上の風", "地上の風（高さ10m）", "wind"),
    Product("wind300", "風 300hPa", "300hPaの風（上空約9000m）", "wind", 300),
    Product("wind500", "風 500hPa", "500hPaの風（上空約5500m）", "wind", 500),
    Product("t500-polar", "北極 500hPa", "北極を中心にした500hPaの気温", "temp", 500, True),
    Product("t850-polar", "北極 850hPa", "北極を中心にした850hPaの気温", "temp", 850, True),
)

# 等圧線は 4hPa ごと（太線と数字は 20hPa ごと）。平滑はしない
ISOBARS = replace(MSL.isolines, thin_interval=4.0, bold_interval=20.0, smooth_sigma=0.0,
                  min_segment_vertices=2)


# ---------------------------------------------------------------- 取得

class Refused(RuntimeError):
    """相手に断られた（403・429）。この回はやめる。"""


def http_get(url: str, rng: "tuple[int, int] | None" = None, *, retries: int = 3) -> bytes:
    headers = dict(UA)
    if rng:
        headers["Range"] = f"bytes={rng[0]}-{rng[1]}"
    delay = 2.0
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                if rng and r.status != 206:
                    raise OSError(f"Range が効かない（{r.status}）")
                data = r.read()
            if rng and len(data) != rng[1] - rng[0] + 1:
                raise OSError(f"途中で切れた（{len(data)}/{rng[1] - rng[0] + 1} バイト）")
            return data
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                raise Refused(f"{exc.code} {url}") from exc
            if exc.code < 500 or attempt == retries:
                raise
        except OSError:
            if attempt == retries:
                raise
        time.sleep(delay)
        delay *= 2
    raise AssertionError("unreachable")


def step_url(run: datetime, step: int, ext: str) -> str:
    return (f"{BASE_URL}/{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/"
            f"{run:%Y%m%d%H}0000-{step}h-oper-fc.{ext}")


def select_ranges(index_text: str, want=WANT) -> dict:
    """.index の行から、欲しい要素の (先頭, 末尾) バイトを拾う。足りなければ例外。"""
    found = {}
    for line in index_text.splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("levtype") == "sfc":
            key = (e["param"], None)
        elif e.get("levtype") == "pl":
            key = (e["param"], int(e["levelist"]))
        else:
            continue
        if key in want:
            found[key] = (e["_offset"], e["_offset"] + e["_length"] - 1)
    missing = [k for k in want if k not in found]
    if missing:
        raise KeyError(f"index に無い要素: {missing}")
    return found


def decode(message: bytes) -> np.ndarray:
    """GRIB 1 通 → (721, 1440)。北が上、左端が西経 180 度。値はそのまま。"""
    import eccodes
    gid = eccodes.codes_new_from_message(message)
    try:
        ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        if (ni, nj) != (1440, 721) or eccodes.codes_get(gid, "jScansPositively") \
                or eccodes.codes_get(gid, "iScansNegatively"):
            raise ValueError(f"想定と違う格子: {ni}x{nj}")
        lon0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees") % 360.0
        values = eccodes.codes_get_values(gid).reshape(nj, ni).astype(np.float32)
    finally:
        eccodes.codes_release(gid)
    return np.roll(values, -int(round((180.0 - lon0) / 0.25)), axis=1)


class Fetcher:
    """1 ステップの要素を取る。要求は 1 つずつ、間をあける。"""

    def __init__(self, run: datetime, delay: float = 0.3):
        self.run = run
        self.delay = delay
        self.requests = 0
        self.bytes = 0

    def _get(self, url, rng=None) -> bytes:
        if self.requests:
            time.sleep(self.delay)
        data = http_get(url, rng)
        self.requests += 1
        self.bytes += len(data)
        return data

    def step(self, step: int, want=WANT) -> dict:
        ranges = select_ranges(self._get(step_url(self.run, step, "index")).decode(), want)
        url = step_url(self.run, step, "grib2")
        return {k: decode(self._get(url, rng)) for k, rng in ranges.items()}


def latest_complete_run(now: "datetime | None" = None) -> datetime:
    """最後のステップ（240h）がある最新のラン。"""
    now = (now or datetime.now(timezone.utc)) - timedelta(hours=6)
    cand = now.replace(hour=(now.hour // 6) * 6, minute=0, second=0, microsecond=0)
    for _ in range(8):
        req = urllib.request.Request(step_url(cand, ALL_STEPS[-1], "index"), method="HEAD", headers=UA)
        try:
            with urllib.request.urlopen(req, timeout=30):
                return cand
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        cand -= timedelta(hours=6)
    raise RuntimeError("直近 2 日に最後まで公開されたランが無い")


def previous_step(step: int) -> int:
    i = ALL_STEPS.index(step)
    return ALL_STEPS[i - 1] if i else 0


# ---------------------------------------------------------------- 描画

JST = timezone(timedelta(hours=9))
CANVAS_W, TOP_H, MAP_H, LEGEND_H, NOTE_H = 960, 180, 800, 110, 160
CANVAS_H = TOP_H + MAP_H + LEGEND_H + NOTE_H
INK, MUTED, PAPER = (20, 28, 40), (80, 92, 108), (255, 255, 255)
GRID_LONS = -180.0 + np.arange(1440) * 0.25   # decode が返す並び
GRID_LATS = 90.0 - np.arange(721) * 0.25
JAPAN_SCALE = 3                 # 1 格子を 3×3 画素に（最近傍）
JAPAN_ROWS = slice(120, 361)    # 北緯 60 → 0 度（241 格子）
JAPAN_COLS = slice(1120, 1440)  # 東経 100 → 179.75 度（320 格子）
ARROW_EVERY = 12                # 矢印は 12 格子（3 度）おきの格子点に

FONT_PATHS = (
    os.environ.get("WEATHER_CHART_FONT", ""),
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
)
_fonts: dict = {}


def font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _fonts:
        path = next((p for p in FONT_PATHS if p and Path(p).is_file()), None)
        if path is None:
            raise RuntimeError("日本語フォントがありません（fonts-noto-cjk を入れるか "
                               "WEATHER_CHART_FONT にフォントのパスを指定してください）")
        _fonts[size] = ImageFont.truetype(path, size)
    return _fonts[size]


def upscale(a: np.ndarray, s: int) -> np.ndarray:
    """最近傍の拡大。値や色を混ぜない。"""
    return np.repeat(np.repeat(a, s, axis=0), s, axis=1) if s > 1 else a


def _japan_mask(mask: np.ndarray, shape: tuple) -> np.ndarray:
    """陸・海岸線のマスク（0〜60°N、100〜180°E を 241×320 で持つ）を、図の画素に合わせる。

    図では格子点が 3×3 画素の中心に来るので、マスクは半格子ぶんずらして置く。"""
    s = JAPAN_SCALE
    img = Image.fromarray((mask * 255).astype(np.uint8)).resize((320 * s, 240 * s), Image.NEAREST)
    h, w = shape
    m = np.asarray(img) > 0
    m = np.pad(m, ((s // 2, h - s // 2 - m.shape[0]), (s // 2, max(0, w - s // 2 - m.shape[1]))), mode="edge")
    return m[:h, :w]


def map_grid(field: np.ndarray, polar: bool) -> np.ndarray:
    """全球の格子 → 図の格子。日本周辺は切り出し、北極は最近傍の置き換え（値は格子のまま）。"""
    if not polar:
        return field[JAPAN_ROWS, JAPAN_COLS]
    lat_row, lon_col, _valid = _polar_lookups()["arctic"]
    return source_grid_for_global(field, GRID_LONS, GRID_LATS)[lat_row, lon_col]


# 500hPa の気温は、アプリの色の表（−40℃ から）では冬の北極と寒気の中心が一色になる。
# サイトの図だけ −56℃ から 4 度ごと。最初が「−56℃ 未満」、最後が「8℃ 以上」。
T500_BOUNDS = tuple(range(-56, 12, 4))
T500_PALETTE = (
    "#1e0530", "#5b1a75", "#8b3fa8", "#c07cc8", "#e6c3e6", "#27307a",
    "#2f5aa3", "#2f8cc0", "#62bcd6", "#b8e0dc", "#3f8f62", "#93c455",
    "#e8e27a", "#f7b940", "#ee7a2a", "#d23a22", "#96161a", "#4a0505",
)


def temp_scale(level: int):
    """気圧面の気温の区切りと色。塗りと凡例の両方がこれを使う。"""
    if level == 500:
        return T500_BOUNDS, T500_PALETTE
    cfg = CONFIGS[f"t{level}"]
    return cfg.bounds, cfg.palette


def shade(product: Product, value: np.ndarray, base: "np.ndarray | None") -> np.ndarray:
    """値の配列（表示の単位）→ 色。色の表はアプリと同じ。"""
    if product.kind in ("precip", "t2m"):
        spec = TP if product.kind == "precip" else T2M
        lut = build_continuous_lut(spec.anchors, spec.vmin, spec.vmax)
        norm = np.clip((value - spec.vmin) / (spec.vmax - spec.vmin), 0.0, 1.0)
        color = lut[(norm * 255.0).astype(np.uint8)]
        t = spec.transparency
        out = np.clip(base.astype(np.float32) * t + color.astype(np.float32) * (1.0 - t), 0, 255).astype(np.uint8)
        if spec.dry_threshold is not None:
            out = np.where((value >= spec.dry_threshold)[..., None], out, base)
        return out
    if product.kind == "wind":
        return apply_binned_lut(value, WIND_BOUNDS_MS, _WIND_LUT)
    bounds, palette = temp_scale(product.level)
    return apply_binned_lut(value, bounds, palette_to_lut(list(palette)))


def contour_lines(field: np.ndarray, levels, s: int):
    """格子の値の等値線。平滑はしない。座標は図の画素（格子点は s×s の中心）。"""
    h, w = field.shape
    offset = (s - 1) / 2.0
    gen = contourpy.contour_generator(x=np.arange(w) * s + offset, y=np.arange(h) * s + offset, z=field)
    for level in levels:
        for line in gen.lines(float(level)):
            if len(line) >= 2:
                yield float(level), line


def draw_isobars(draw: ImageDraw.ImageDraw, msl_hpa: np.ndarray, s: int, size: tuple) -> None:
    step = ISOBARS.thin_interval
    levels = np.arange(np.ceil(msl_hpa.min() / step) * step, msl_hpa.max() + 1e-6, step)
    labels = []
    for level, line in contour_lines(msl_hpa, levels, s):
        bold = abs(level / ISOBARS.bold_interval - round(level / ISOBARS.bold_interval)) < 1e-6
        draw.line([tuple(p) for p in line], fill=(255, 255, 255), width=3 if bold else 1)
        if bold and len(line) >= 40:
            x, y = line[len(line) // 2]
            if 40 < x < size[0] - 40 and 20 < y < size[1] - 20 \
                    and all(abs(x - a) > 80 or abs(y - b) > 40 for a, b, _ in labels):
                labels.append((float(x), float(y), f"{level:.0f}"))
    f = font(22)
    for x, y, text in labels:
        draw.rounded_rectangle((x - 33, y - 15, x + 33, y + 15), radius=12, fill=PAPER)
        draw.text((x, y), text, font=f, fill=INK, anchor="mm")


def draw_arrows(draw: ImageDraw.ImageDraw, u: np.ndarray, v: np.ndarray, s: int, level) -> None:
    """格子点の風の向き。矢印の中心がその格子点。長さは風速に比例。"""
    typical = 10.0 if level is None else min(60.0, 5 + 0.3 * level)
    per_ms = ARROW_EVERY * s / typical
    half = ARROW_EVERY // 2
    for j in range(half, u.shape[0], ARROW_EVERY):
        for i in range(half, u.shape[1], ARROW_EVERY):
            dx, dy = float(u[j, i]) * per_ms, -float(v[j, i]) * per_ms
            length = float(np.hypot(dx, dy))
            if length < 1.0:
                continue
            cx, cy = i * s + (s - 1) / 2.0, j * s + (s - 1) / 2.0
            tip = (cx + dx / 2, cy + dy / 2)
            ux, uy = dx / length, dy / length
            head = min(9.0, length * 0.6)
            strokes = [[(cx - dx / 2, cy - dy / 2), tip]]
            for sign in (1, -1):
                strokes.append([tip, (tip[0] - (ux * 0.87 - sign * uy * 0.5) * head,
                                      tip[1] - (uy * 0.87 + sign * ux * 0.5) * head)])
            for color, width in ((INK, 4), (PAPER, 2)):
                for line in strokes:
                    draw.line(line, fill=color, width=width)


def render_map(product: Product, fields: dict, prev_tp: "np.ndarray | None", step: int) -> Image.Image:
    """地図の部分だけ。fields は全球の格子（decode の返り値、GRIB の単位）。"""
    polar = product.polar
    s = 1 if polar else JAPAN_SCALE
    base = None
    if product.kind in ("precip", "t2m"):
        shape = (241 * s, 320 * s)
        base = np.empty((*shape, 3), dtype=np.uint8)
        base[:] = SEA_RGB
        base[_japan_mask(land_mask("japan"), shape)] = LAND_RGB

    u = v = None
    if product.kind == "precip":
        if step == 0:
            value = np.zeros((241, 320), dtype=np.float32)
        else:
            before = 0.0 if prev_tp is None else prev_tp
            # 積算の差 = その期間の降水量。格納の丸めで僅かに負になる所は 0
            value = map_grid(np.maximum(fields[("tp", None)] - before, 0.0), False) * 1000.0
    elif product.kind == "t2m":
        value = map_grid(fields[("2t", None)], False) - 273.15
    elif product.kind == "temp":
        value = map_grid(fields[("t", product.level)], polar) - 273.15
    else:
        names = ("10u", "10v") if product.level is None else ("u", "v")
        u = map_grid(fields[(names[0], product.level)], False)
        v = map_grid(fields[(names[1], product.level)], False)
        value = np.hypot(u, v)

    rgb = np.array(shade(product, upscale(value, s), base))
    if polar:
        coast = coastline_mask("arctic")
        rgb[coast] = (5, 5, 8)
        rgb[~_polar_lookups()["arctic"][2]] = PAPER
    else:
        rgb[_japan_mask(coastline_mask("japan"), rgb.shape[:2])] = (5, 5, 8)
    img = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(img)

    if product.kind == "precip":
        draw_isobars(draw, map_grid(fields[("msl", None)], False) / 100.0, s, img.size)
    elif product.kind == "temp" and not polar:
        for _level, line in contour_lines(value, [0.0], s):
            draw.line([tuple(p) for p in line], fill=INK, width=2)
    elif product.kind == "wind":
        draw_arrows(draw, u, v, s, product.level)
    return img


def jst_text(t: datetime, *, year: bool = False) -> str:
    t = t.astimezone(JST)
    head = f"{t.year}年" if year else ""
    return f"{head}{t.month}月{t.day}日({'月火水木金土日'[t.weekday()]}) {t.hour}時"


def caption(product: Product, run: datetime, step: int) -> "tuple[str, str, str]":
    """(見出し, 対象の時刻, 初期時刻)。"""
    valid = run + timedelta(hours=step)
    title = product.title
    target = f"{jst_text(valid)}（日本時間）"
    if product.kind == "precip":
        if step == 0:
            title = "海面気圧（初期時刻は降水量なし）"
        else:
            hours = step - previous_step(step)
            title = f"海面気圧と、前{hours}時間の降水量"
            start = (valid - timedelta(hours=hours)).astimezone(JST)
            end = valid.astimezone(JST)
            same = start.date() == end.date()
            period_end = f"{end.hour}時" if same else jst_text(valid)
            target = f"{jst_text(valid - timedelta(hours=hours))}〜{period_end}（日本時間）"
    init = f"初期時刻 {jst_text(run, year=True)}（日本時間） ＋{step}時間"
    return title, target, init


def legend_segments(product: Product):
    """凡例の帯: ([(左の色の値, 右の値), ...], ラベル, 単位の説明)。"""
    if product.kind == "precip":
        ticks = (1.0, *TP.legend_ticks)
        return ticks, "降水量 mm（1mm未満は塗らない）　等圧線は4hPaごと"
    if product.kind == "t2m":
        return T2M.legend_ticks, "気温 ℃"
    if product.kind == "wind":
        return tuple(float(b) for b in WIND_BOUNDS_MS), "風速 m/s　矢印は風の向き（長いほど強い）"
    bounds = tuple(float(b) for b in temp_scale(product.level)[0])
    zero = "" if product.polar else "　黒い線は0℃"
    return bounds, f"気温 ℃{zero}"


def draw_legend(canvas: Image.Image, product: Product, top: int) -> None:
    draw = ImageDraw.Draw(canvas)
    ticks, unit = legend_segments(product)
    left, right, bar_top, bar_h = 40, CANVAS_W - 40, top + 38, 30
    draw.text((left, top), unit, font=font(28), fill=INK)
    n = len(ticks) - 1
    seg = (right - left) / n
    for k in range(n):
        x0, x1 = round(left + k * seg), round(left + (k + 1) * seg)
        value = np.linspace(ticks[k], ticks[k + 1], x1 - x0, endpoint=False, dtype=np.float32)[None, :]
        base = None
        if product.kind in ("precip", "t2m"):
            base = np.full((1, x1 - x0, 3), LAND_RGB, dtype=np.uint8)
        strip = shade(product, value, base)
        canvas.paste(Image.fromarray(np.repeat(strip, bar_h, axis=0)), (x0, bar_top))
    every = 2 if n > 14 else 1
    for k in range(0, n + 1, every):
        draw.text((left + k * seg, bar_top + bar_h + 4), f"{ticks[k]:g}", font=font(28), fill=INK, anchor="ma")


def render(product: Product, fields: dict, prev_tp: "np.ndarray | None",
           run: datetime, step: int) -> Image.Image:
    """図 1 枚。大きさは製品とステップによらず同じ（ページで図の位置が動かないように）。"""
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), PAPER)
    draw = ImageDraw.Draw(canvas)
    title, target, init = caption(product, run, step)
    draw.text((24, 12), title, font=font(42), fill=INK)
    draw.text((24, 74), target, font=font(40), fill=INK)
    sub = "経度0度が上、東経90度が左。北緯30度まで" if product.polar else ""
    draw.text((24, 132), init, font=font(28), fill=MUTED)
    m = render_map(product, fields, prev_tp, step)
    canvas.paste(m, ((CANVAS_W - m.width) // 2, TOP_H + (MAP_H - m.height) // 2))
    if sub:
        draw.text((CANVAS_W - 16, TOP_H + MAP_H - 4), sub, font=font(22), fill=MUTED, anchor="rd")
    draw_legend(canvas, product, TOP_H + MAP_H + 4)
    y = TOP_H + MAP_H + LEGEND_H + 12
    draw.text((24, y), NOTICE[0], font=font(30), fill=INK)
    draw.text((24, y + 44), NOTICE[1], font=font(30), fill=INK)
    draw.text((24, y + 96), f"出典: {ATTRIBUTION} を加工して作図", font=font(28), fill=MUTED)
    draw.text((CANVAS_W - 24, y + 96), "weather.time-j.net", font=font(22), fill=MUTED, anchor="ra")
    return canvas


# ---------------------------------------------------------------- 1 ラン分

def image_path(run_dir: Path, product: str, step: int) -> Path:
    return run_dir / product / f"{step:03d}.webp"


def save_image(img: Image.Image, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    # 可逆で保存する（色が格子の値を表すので、にじませない）
    img.save(tmp, format="WEBP", lossless=True, quality=70, method=4)
    tmp.replace(target)


def render_step(fetcher: Fetcher, run_dir: Path, step: int, tp_cache: dict) -> None:
    fields = fetcher.step(step)
    prev = previous_step(step)
    prev_tp = None
    if prev:
        prev_tp = tp_cache.get(prev)
        if prev_tp is None:        # 再開や、前のステップが失敗した後
            prev_tp = fetcher.step(prev, (("tp", None),))[("tp", None)]
    for product in PRODUCTS:
        save_image(render(product, fields, prev_tp, fetcher.run, step), image_path(run_dir, product.key, step))
    tp_cache.clear()
    tp_cache[step] = fields[("tp", None)]


def read_latest(out: Path) -> "dict | None":
    try:
        return json.loads((out / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_latest(out: Path, run: datetime, steps: list) -> None:
    latest = {
        "run": f"{run:%Y-%m-%dT%H}:00Z",
        "dir": f"{run:%Y%m%d%H}",
        "steps": steps,
        "products": [{"key": p.key, "label": p.label} for p in PRODUCTS],
        "attribution": ATTRIBUTION,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    tmp = out / "latest.json.tmp"
    tmp.write_text(json.dumps(latest, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out / "latest.json")


def publish(out: Path, work: Path, *, run: "datetime | None" = None, steps: "list | None" = None,
            delay: float = 0.3) -> int:
    """1 ラン分を作って公開の置き場所に移す。0 = することが無いか、できた。1 = そろわなかった。"""
    steps = list(steps or ALL_STEPS)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    with (work / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.info("前の回がまだ動いています")
            return 0
        explicit = run is not None
        run = run or latest_complete_run()
        tag = f"{run:%Y%m%d%H}"
        current = read_latest(out)
        if current and set(steps) <= set(current["steps"]) and current["dir"] == tag:
            logger.info("%s は公開の置き場所にできています", tag)
            return 0
        if current and current["dir"] > tag and not explicit:
            logger.info("公開中の %s より新しいランはありません", current["dir"])
            return 0

        for old in work.iterdir():          # 前のランの作りかけは捨てる
            if old.is_dir() and old.name != tag:
                shutil.rmtree(old)
        stage = work / tag
        fetcher = Fetcher(run, delay)
        tp_cache: dict = {}
        failed, in_a_row = [], 0
        started = time.monotonic()
        for step in steps:
            if all(image_path(stage, p.key, step).is_file() for p in PRODUCTS):
                continue
            try:
                render_step(fetcher, stage, step, tp_cache)
                in_a_row = 0
                logger.info("%s +%dh: %d 枚", tag, step, len(PRODUCTS))
            except Refused as exc:
                logger.error("断られたので、この回はやめます: %s", exc)
                failed.append(step)
                break
            except Exception as exc:        # このステップは次の回に埋める
                logger.warning("%s +%dh を飛ばします: %s", tag, step, exc)
                failed.append(step)
                in_a_row += 1
                if in_a_row >= 3:
                    logger.error("続けて失敗したので、この回はやめます")
                    break
        logger.info("要求 %d 回、%.1f MB、%.0f 秒", fetcher.requests, fetcher.bytes / 1e6,
                    time.monotonic() - started)

        missing = [s for s in steps if not all(image_path(stage, p.key, s).is_file() for p in PRODUCTS)]
        if missing:
            logger.warning("%s は %d ステップ足りません。前のランを見せたままにします", tag, len(missing))
            return 1
        target = out / tag
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(stage), str(target))
        write_latest(out, run, steps)      # 最後に替える
        # 1 つ前のランは残す（開いたままのページが読み続けられるように）
        keep = {tag, current["dir"] if current else tag}
        for old in out.iterdir():
            if old.is_dir() and old.name.isdigit() and old.name not in keep:
                shutil.rmtree(old)
        logger.info("公開の置き場所にできました: %s", target)
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="サイトの数値予報の地図（ECMWF、日本周辺）")
    ap.add_argument("--out", required=True, help="公開する置き場所（中身が WEATHER_CHARTS_BASE になる）")
    ap.add_argument("--work", help="作りかけの置き場所（省略時は {out}-work）")
    ap.add_argument("--run", help="YYYYMMDDHH（省略時は最新の揃ったラン）")
    ap.add_argument("--steps", default="all", help="'all' かカンマ区切りの時数（試すとき）")
    ap.add_argument("--delay", type=float, default=0.3, help="要求の間隔（秒）")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    out = Path(args.out).expanduser().resolve()
    work = Path(args.work).expanduser().resolve() if args.work else out.with_name(out.name + "-work")
    run = datetime.strptime(args.run, "%Y%m%d%H").replace(tzinfo=timezone.utc) if args.run else None
    steps = None
    if args.steps != "all":
        steps = sorted(int(s) for s in args.steps.split(","))
        if not set(steps) <= set(ALL_STEPS):
            ap.error("--steps に公開されていない時数があります")
    return publish(out, work, run=run, steps=steps, delay=args.delay)


if __name__ == "__main__":
    sys.exit(main())
