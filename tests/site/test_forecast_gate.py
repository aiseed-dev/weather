# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""/forecast/ は WEATHER_CHARTS_BASE を設定したときだけ。無ければページもメニューも今のまま。"""

import re
import sys
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[2] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import generate  # noqa: E402

BASE = "https://charts.example.test/site-charts"


def build(tmp_path, monkeypatch, base):
    if base is None:
        monkeypatch.delenv("WEATHER_CHARTS_BASE", raising=False)
    else:
        monkeypatch.setenv("WEATHER_CHARTS_BASE", base)
    monkeypatch.setattr(generate, "PUBLIC", tmp_path)
    env = generate.make_env()
    generate.build_forecast(env)
    generate.build_gfs_guide(env)
    generate.build_about(env)

    def page(rel):
        return (tmp_path / rel).read_text(encoding="utf-8")
    return page, generate.legacy_redirects([])


@pytest.mark.parametrize("base", [None, "", "  "])
def test_without_setting_nothing_changes(tmp_path, monkeypatch, base):
    (tmp_path / "forecast").mkdir()                     # 前に設定して作ったページは消える
    (tmp_path / "forecast" / "index.html").write_text("old")
    page, redirects = build(tmp_path, monkeypatch, base)
    assert not (tmp_path / "forecast").exists()
    assert "/forecast /app/forecast/ 301" in redirects
    assert "/forecast/* /app/forecast/ 301" in redirects
    for rel in ("about/index.html", "gfs-guide/index.html"):
        html = page(rel)
        assert 'href="/forecast/"' not in html
        assert "独自の予報はしません" not in html
    assert "このサイトは予報を行いません" in page("about/index.html")
    assert "気象業務法のため" in page("gfs-guide/index.html")


def test_with_setting(tmp_path, monkeypatch):
    page, redirects = build(tmp_path, monkeypatch, BASE + "/")
    html = page("forecast/index.html")
    assert f'var BASE = "{BASE}";' in html
    for word in ("大きな誤差を含むことがあります", "気象庁の予報ではありません",
                 "ECMWF Open Data", "CC BY 4.0", "加工して作図"):
        assert word in html
    assert not re.search(r"GFS の|アンサンブル|ens-", html.split('<div class="fc">')[1])
    assert not [r for r in redirects if r.startswith(("/forecast ", "/forecast/*", "/forecast/ "))]
    assert "/forcast /app/forecast/ 301" in redirects
    about = page("about/index.html")
    assert "独自の予報はしません" in about and "このサイトは予報を行いません" not in about
    assert "防災情報は扱っていません" in about           # 変えない
    assert 'href="/forecast/"' in about and "数値予報</a>" in about   # 本文とメニュー
    guide = page("gfs-guide/index.html")
    assert 'href="/forecast/"' in guide and "気象業務法のため" not in guide
