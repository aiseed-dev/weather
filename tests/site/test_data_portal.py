# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""WeatherStatic の「データ」の入口: 平年値・観測所の書き出しと、catalog.json・llms.txt・JSON-LD。

説明が実物とずれないこと、無いファイルにリンクしないこと、途中の数を全体の数として出さないこと。
"""

import csv
import gzip
import io
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
import pytest

SITE = Path(__file__).resolve().parents[2] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import export_normals as en  # noqa: E402
import export_stations as es  # noqa: E402
from weatherlib import datasets, download_page, portal  # noqa: E402

ORIGIN = "https://weather.time-j.net"
DAILY_HEAD = [c["name"] for c in datasets.DAILY_COLUMNS]


def write_csv_gz(path: Path, rows: list[dict]) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, DAILY_HEAD, lineterminator="\n", restval="")
    w.writeheader()
    w.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(buf.getvalue().encode(), mtime=0))


def day(d, code=47662, **kw):
    return {"date": d, "station_code": code, "station_name": "東京", **kw}


@pytest.fixture
def tree(tmp_path):
    """master/ と dist/daily/ の小さな 1 組（東京と、雨だけで最近始まった地点）。"""
    m = tmp_path / "master"
    (m / "normals").mkdir(parents=True)
    (m / "stations.json").write_text(json.dumps({"stations": {"47662": {
        "amedas": "44132", "name": "東京", "pref": "東京都", "etrn": {"prec_no": 44, "block_no": "47662"}}}}))
    nml = {"name": "東京",
           "monthly": {"tavg": [54] + [None] * 11, "precip": [597] * 12, "year": {"tavg": 158}},
           "daily": {"2": {"tmin": [20] * 28 + [None]}}}
    (m / "normals" / "47662.json").write_text(json.dumps(nml))
    d = tmp_path / "dist" / "daily"
    write_csv_gz(d / "stations" / "47662.csv.gz", [
        day("1994-07-01", tmax="39.1", tmax_q=8, tmin="25.0", precip="0.0", precip_q=8),
        day("1994-07-02", tmax="45.0", tmax_q=4, tmin="24.0"),          # 資料不足値は記録に入れない
        day("2026-12-01", tmax="12.0", tmax_q=8, sun="5.0"),
    ])
    write_csv_gz(d / "stations" / "1098.csv.gz", [day("2026-08-20", 1098, precip="3.0", precip_q=8)])
    stations = [{"code": 47662, "name": "東京", "active": True, "first": "1994-07-01", "last": "2026-12-01"},
                {"code": 1098, "name": "福原旭", "active": True, "first": "2026-08-20", "last": "2026-08-20"}]
    (d / "stations.json").write_text(json.dumps({"stations": stations}))
    (d / "manifest.json").write_text(json.dumps({
        "coverage": "1994-07-01..2026-12-01",
        "tables": [{"path": f"stations/{c}.csv.gz", "sha256": str(c), "bytes": 1} for c in (47662, 1098)]}))
    return tmp_path


def inputs(tree):
    return es.Inputs(tree, tree / "dist" / "stations")


def test_normals_keeps_names_of_daily_and_drops_empty_feb29(tree):
    info = en.export(tree / "master", tree / "dist" / "normals")
    out = tree / "dist" / "normals"
    netCDF4 = pytest.importorskip("netCDF4")
    with netCDF4.Dataset(out / "normals.nc") as ds:
        assert ds["tavg_month"][0, 0] == pytest.approx(5.4)
        assert ds["tavg_month"][0, 1] is np.ma.masked and ds["sun_month"][0, 0] is np.ma.masked
    assert not list(out.glob("*.csv*"))                     # CSV は 2026-12-28 にやめた
    assert info["feb29_rows"] == 0
    assert not en.pending(tree / "master", out)          # 元が同じなら走らせない


def test_normals_without_polars_makes_netcdf_only_and_removes_old_csv(tree, monkeypatch):
    monkeypatch.setattr(en, "have_polars", lambda: False)
    out = tree / "dist" / "normals"
    out.mkdir(parents=True)
    for old in ("monthly.csv", "annual.csv", "daily.csv.gz"):
        (out / old).write_text("old")
    en.export(tree / "master", out)
    assert (out / "normals.nc").is_file() and not (out / "daily.parquet").exists()
    assert not list(out.glob("*.csv*"))


def test_records_follow_quality_rule_and_state_periods(tree):
    assert es.export(inputs(tree), ORIGIN, 100) == 0
    j = json.loads((tree / "dist/stations/station/47662.json").read_text(encoding="utf-8"))
    top = j["records"]["tmax_highest"]
    assert top["list"][0] == {"value": 39.1, "date": "1994-07-01"}
    assert top["period"] == "1994-07-01/2026-12-01"
    assert j["elements"]["sun"] == {"first": "2026-12-01", "last": "2026-12-01", "days": 1}
    meta = json.loads((tree / "dist/stations/meta.json").read_text(encoding="utf-8"))
    assert meta["elements"]["precip"] == {"stations": 2, "first": "1994-07-01", "last": "2026-08-20",
                                          "recent_only": 1, "recent_first": "2026-08-20"}
    assert not es.pending(inputs(tree), ORIGIN)


def test_partial_run_does_not_claim_totals(tree):
    assert es.export(inputs(tree), ORIGIN, 0) == 2
    meta = json.loads((tree / "dist/stations/meta.json").read_text(encoding="utf-8"))
    assert meta["complete"] is False and meta["elements"] is None
    assert es.pending(inputs(tree), ORIGIN)


def build_public(tree):
    import shutil
    en.export(tree / "master", tree / "dist" / "normals")
    es.export(inputs(tree), ORIGIN, 100)
    data = tree / "public" / "data"
    shutil.copytree(tree / "dist" / "daily", data / "daily")
    shutil.copytree(tree / "dist" / "normals", data / "normals", ignore=shutil.ignore_patterns(".*", "meta.json"))
    shutil.copytree(tree / "dist" / "stations", data, ignore=shutil.ignore_patterns(".*", "meta.json"),
                    dirs_exist_ok=True)
    return portal.collect(tree / "public", tree / "dist")


def test_every_url_in_generated_docs_exists(tree):
    entries = build_public(tree)
    ids = [e["id"] for e in entries]
    assert ids == ["daily", "normals", "stations"]       # 無いデータ（10 分値・時刻別）は出さない
    public = tree / "public"
    text = "\n".join([portal.llms_txt(entries, public), portal.index_markdown(entries),
                      json.dumps(portal.catalog(entries), ensure_ascii=False),
                      *(portal.markdown(e) for e in entries)])
    base = datasets.DATA_BASE + "/"
    seen = 0
    for url in re.findall(re.escape(base) + r"[A-Za-z0-9_./{}-]+", text):
        rel = url[len(base):].rstrip(".")
        if rel in ("", "catalog.json", "index.md") or rel.endswith(".md"):
            continue                                    # 説明のファイルは generate.py が書く
        seen += 1
        pattern = re.sub(r"\{[^}]+\}", "*", rel).rstrip("/")
        assert any((public / "data").glob(pattern)), url
    assert seen > 10


def test_jsonld_is_a_valid_dataset(tree):
    for e in build_public(tree):
        d = json.loads(portal.jsonld_text(portal.jsonld_dataset(e)))
        assert d["@type"] == "Dataset" and 50 <= len(d["description"]) <= 5000
        assert d["distribution"] and all("{" not in x["contentUrl"] for x in d["distribution"])


def test_examples_are_formatted(tree):
    for e in build_public(tree):
        for x in e["examples"]:
            compile(x["code"], e["id"], "exec")
            assert "{data}" not in x["code"] and "{code}" not in x["code"]


def test_latest_fields_match_generator():
    src = (SITE / "generate_status.py").read_text(encoding="utf-8")
    assert 'datasets.names(datasets.LATEST_FIELDS)' in src
    assert len(datasets.LATEST_FIELDS) == 14


def test_headers_do_not_repeat_the_same_header():
    """Pages は当てはまる規則のヘッダをカンマでつなぐので、同じヘッダが 2 回付くと壊れる。"""
    import generate
    rules, current = [], None
    for line in generate.HEADERS:
        if line.startswith("/"):
            current = (line, [])
            rules.append(current)
        elif line.strip():
            current[1].append(line.split(":")[0].strip())
    for path in ("/data/daily/stations/1.csv.gz", "/data/stations.json", "/data/station/1.json",
                 "/data/world/x.json", "/data/amedas/index.json", "/data/amedas/archive/2026/08-2.nc",
                 "/data/daily/index.md", "/llms.txt"):
        got = [h for pat, hs in rules if re.fullmatch(re.escape(pat).replace(r"\*", ".*"), path) for h in hs]
        assert len(got) == len(set(got)), (path, got)
        assert "Access-Control-Allow-Origin" in got


def test_station_list_drops_the_old_csv_and_keeps_changes_in_json(tree):
    out = tree / "dist" / "stations"
    out.mkdir(parents=True, exist_ok=True)
    for old in ("stations.csv", "station_changes.csv"):
        (out / old).write_text("old")
    assert es.pending(inputs(tree), ORIGIN)
    assert es.export(inputs(tree), ORIGIN, 100) == 0
    assert not list(out.glob("*.csv"))
    assert json.loads((out / "stations.json").read_text(encoding="utf-8"))["changes"] == []


def test_station_list_tells_when_each_element_starts():
    got = es.element_firsts({"tmax": {"first": "1907-01-01"}, "sun": None})
    assert got == {"tmax_first": "1907-01-01", "precip_first": None, "sun_first": None}
    assert set(got) <= {c["name"] for c in datasets.STATIONS_COLUMNS}


def test_hourly_facts_count_the_common_range_and_mention_the_rest():
    index = {"stations": {"1": {"temp": [[1991, 2020]]}, "2": {"temp": [[1991, 2020]]},
                          "3": {"temp": [[1991, 2026]]}, "4": {}}}
    assert portal.hourly_facts(index) == [("気温", "1991〜2020 年 2 地点、ほか 1 地点は年が違う")]
    assert portal.hourly_facts(None) == [("期間・地点数", "地点と項目で違います（index.json）")]


def test_hourly_index_falls_back_to_the_last_copy(tmp_path):
    """R2 を読めない日も頁は出す。前の控えがあればそれを使う。"""
    cache = tmp_path / "hourly_index.json"
    assert portal.hourly_index("http://127.0.0.1:9/hourly", cache) is None
    cache.write_text('{"stations": {"1": {}}}')
    os.utime(cache, (0, 0))
    assert portal.hourly_index("http://127.0.0.1:9/hourly", cache) == {"stations": {"1": {}}}
    assert portal.hourly_index("", cache) is None


def test_normals_netcdf_has_the_same_values_as_the_csv(tree):
    netCDF4 = pytest.importorskip("netCDF4")
    out = tree / "dist" / "normals"
    en.export(tree / "master", out)
    with netCDF4.Dataset(out / "normals.nc") as ds:
        assert list(ds["station_code"][:]) == [47662] and ds["station_name"][0] == "東京"
        assert ds.period == "1991-2020" and "気象庁" in ds.attribution and ds.license
        assert ds["tavg_month"].units == "degC" and ds["precip_year"].units == "mm"
        nml = json.loads((tree / "master" / "normals" / "47662.json").read_text())
        for row in en.monthly_rows(47662, "東京", nml):
            r = dict(zip(datasets.names(datasets.NORMALS_MONTHLY_COLUMNS), row))
            for e in datasets.NORMAL_ELEMENTS:
                v = ds[f"{e}_month"][0, int(r["month"]) - 1]
                assert (None if v is np.ma.masked else round(float(v), 1)) == r[e], (r["month"], e)
        assert ds["tavg_year"][0] == pytest.approx(15.8) and ds["precip_year"][0] is np.ma.masked
        assert ds["tmin_day"][0, 1, 0] == pytest.approx(2.0)
        assert ds["tmin_day"][0, 1, 28] is np.ma.masked          # 元に値の無い 2 月 29 日
        assert ds["tmin_day"][0, 0, 0] is np.ma.masked
    assert not (out / "hourly.nc").exists()                      # 推定が無ければ作らない

    first, stamp = (out / "normals.nc").read_bytes(), (out / "normals.nc").stat().st_mtime_ns
    en.export(tree / "master", out)
    assert (out / "normals.nc").stat().st_mtime_ns == stamp and (out / "normals.nc").read_bytes() == first
    (out / "normals.nc").unlink()                                # 前の版が作った所には、足りない分を作る
    assert en.pending(tree / "master", out)


def test_hourly_estimate_goes_to_its_own_netcdf(tree):
    netCDF4 = pytest.importorskip("netCDF4")
    src = tree / "master" / "normals_hourly"
    src.mkdir()
    (src / "47662.json").write_text(json.dumps(
        {"name": "東京", "daily": {"1": {"temp": [list(range(24)), []]}}}))
    out = tree / "dist" / "normals"
    en.export(tree / "master", out)
    with netCDF4.Dataset(out / "hourly.nc") as ds:
        assert "推定" in ds.title and "気象庁の平年値ではありません" in ds.note
        assert ds["temp"].dimensions == ("station", "month", "day", "hour")
        assert ds["temp"][0, 0, 0, 23] == pytest.approx(2.3) and ds["hour"][23] == 24
        assert ds["temp"][0, 0, 1, 0] is np.ma.masked
    with netCDF4.Dataset(out / "normals.nc") as ds:
        assert "temp" not in ds.variables


# ---------------------------------------------------------------- 時別の NetCDF と Excel（files.json）

BASE_URL = "http://127.0.0.1:9/hourly"        # つながらない所。試験は通信しない
LISTED = {"months": {"1996-07": {"bytes": 700_000, "elements": {"temp": 2}},
                     "1997-01": {"bytes": 650_000, "elements": {"temp": 2, "precip": 1}},
                     "2000-12": {"bytes": 640_000, "elements": {"temp": 1}}},
          "stations": {"47662": {"nc": 400_000, "xlsx": 1_200_000,
                                 "first": "1996-01-01T01:00", "last": "2001-01-01T00:00"},
                       "1098": {"nc": 30_000, "first": "1996-07-01T01:00", "last": "1996-08-01T00:00"}}}


def build_hourly(tree, listed):
    build_public(tree)
    (tree / "dist" / "hourly_index.json").write_text(json.dumps(
        {"stations": {"47662": {"temp": [[1996, 2000]]}}}))        # 控えが新しいので読みに行かない
    listed = portal._check_files(listed) if listed else {}
    return portal.collect(tree / "public", tree / "dist", BASE_URL, listed)


def all_docs(tree, entries) -> str:
    return "\n".join([portal.llms_txt(entries, tree / "public"), json.dumps(portal.catalog(entries), ensure_ascii=False),
                      *(portal.markdown(e) for e in entries), str(portal.goals(entries))])


def test_hourly_guidance_is_netcdf_and_excel_when_files_json_is_read(tree):
    entries = build_hourly(tree, LISTED)
    h = next(e for e in entries if e["id"] == "hourly")
    assert h["page_path"] == "/data/download/" and h["period"] == "1996-01-01/2000-12-31"
    assert dict(h["facts"])["気温"] == "1996〜2000 年、2 地点"
    assert dict(h["facts"])["降水量"] == "1997〜1997 年、1 地点"
    urls = [f.get("url") or f["url_template"] for f in h["files"]]
    assert urls == [f"{BASE_URL}/{x}" for x in ("months/{yyyy}-{mm}.nc", "stations/{code}.nc",
                                                "stations/{code}.xlsx", "files.json", "index.json")]
    assert [c["name"] for c in h["columns"]][-6:] == ["time_jst", "temp", "temp_q", "temp_homog", "precip", "precip_q"]
    hourly_text = portal.markdown(h) + json.dumps(portal.catalog([h])["datasets"], ensure_ascii=False)
    assert "CSV" not in hourly_text and ".csv" not in hourly_text
    llms = portal.llms_txt(entries, tree / "public")
    assert f"{BASE_URL}/stations/{{code}}.nc （例 {BASE_URL}/stations/47662.nc 、391 KB）" in llms
    assert ".csv" not in llms and "CSV" not in all_docs(tree, entries).split("変更の記録")[0].replace(
        "平年値の CSV", "")
    for x in h["examples"]:
        compile(x["code"], "hourly", "exec")


@pytest.mark.parametrize("listed", [None, {}])
def test_hourly_guidance_stays_csv_until_files_json_is_read(tree, listed):
    entries = build_hourly(tree, listed)
    h = next(e for e in entries if e["id"] == "hourly")
    assert h["page_path"] == "/data/custom/"
    assert f"{BASE_URL}/{{code}}/{{year}}.csv.gz" in [f.get("url_template") for f in h["files"]]
    assert dict((i, f) for _, i, f in portal.goals(entries))["hourly"].startswith("地点 × 年の CSV")
    assert ".csv.gz は、gzip 圧縮の CSV" in portal.llms_txt(entries, tree / "public")


def test_hourly_is_hidden_without_a_base(tree):
    build_public(tree)
    entries = portal.collect(tree / "public", tree / "dist", "")
    assert "hourly" not in [e["id"] for e in entries]
    assert download_page.context(tree / "public", "", portal._check_files(LISTED))["hourly"] is None


def test_hourly_files_reads_the_last_copy_and_never_raises(tmp_path):
    cache = tmp_path / "hourly_files.json"
    assert portal.hourly_files(BASE_URL, cache) == {}
    cache.write_text(json.dumps(LISTED))
    os.utime(cache, (0, 0))                                   # 古い控え: 読み直せないので、そのまま使う
    got = portal.hourly_files(BASE_URL + "/", cache)
    assert got["stations"]["47662"]["years"] == (1996, 2000) and got["stations"]["1098"]["years"] == (1996, 1996)
    assert portal.hourly_files("", cache) == {}
    for broken in ("[]", "{}", '{"months": {}, "stations": {}}', "x"):
        cache.write_text(broken)
        assert portal.hourly_files(BASE_URL, cache) == {}


def test_download_page_links_are_exactly_the_files_in_files_json(tree):
    import generate
    listed = portal._check_files(LISTED)
    build_public(tree)
    ctx = download_page.context(tree / "public", BASE_URL, listed)
    html = generate.make_env().get_template("data/download.html").render(
        page_title="t", nav_active="data", build_year=2026, dl_js_v="0", hourly_base=BASE_URL + "/", **ctx)
    links = re.findall(rf'href="{re.escape(BASE_URL)}/([^"]+)"', html)
    assert sorted(links) == sorted(f"months/{m}.nc" for m in LISTED["months"])
    assert html.count('data-ev="dl_hourly_month_nc"') == 3
    assert "今あるのは気温（1996〜2000年）、降水量（1997〜1997年）です。" in html
    rows = {r[0]: r[9:] for r in ctx["stations"]}
    assert rows == {47662: ["391KB", "1.1MB", "1996〜2000年"], 1098: ["29KB", None, "1996年"]}
    without = download_page.context(tree / "public", BASE_URL, {})
    assert without["hourly"] is None and all(r[9:] == [None, None, None] for r in without["stations"])


def test_hourly_columns_and_examples_match_the_real_files(tmp_path, monkeypatch, capsys):
    """export_hourly_files.py で作った物で、変数の表と案内の例（書いたまま）を確かめる。"""
    netCDF4 = pytest.importorskip("netCDF4")
    pytest.importorskip("xarray")
    import urllib.request
    import test_export_hourly_files as made

    made.make_data(tmp_path / "data")
    out = made.run(tmp_path)
    listed = portal._check_files(json.loads((out / "files.json").read_text(encoding="utf-8")))
    elements = list(portal.hourly_elements(listed))
    assert set(elements) <= set(datasets.HOURLY_NC_ELEMENTS)
    want = {c["name"] for c in datasets.hourly_nc_columns(elements)}
    with netCDF4.Dataset(next((out / "months").glob("*.nc"))) as ds:
        assert set(ds.variables) == want

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(urllib.request, "urlretrieve",
                        lambda url, name: Path(name).write_bytes((out / url.removeprefix(BASE_URL + "/")).read_bytes()))
    months = sorted(listed["months"])
    july = ([m for m in months if m.endswith("-07")] or months)[-1]
    fill = {"hourly_base": BASE_URL, "h_station": "47895", "h_ym": july}
    for x in datasets.by_id("hourly")["examples"]:
        exec(compile(x["code"].format(**fill), x["title"], "exec"), {})
    assert "date" in capsys.readouterr().out
