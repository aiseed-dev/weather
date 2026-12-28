# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""WeatherStatic/export_tables.py: NetCDF から作る Parquet・CSV と、公開を止めないこと。"""

import gzip
import io
import json
import os
import sys
from datetime import date
from pathlib import Path

import netCDF4
import numpy as np
import polars as pl
import pytest

SITE = Path(__file__).resolve().parents[1] / "WeatherStatic"
sys.path.insert(0, str(SITE))

import export_tables as et  # noqa: E402

FILL, FILL_B = -32768, -128
D0 = (date(2024, 1, 1) - et.EPOCH).days
SCALED = ("tmax", "tmin", "tavg", "precip", "sun")


def make_nc(path: Path, codes, names, data: dict[str, list]) -> None:
    """export_dist.py と同じ形の小さな NetCDF。data に無い変数は欠測だけ。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_day = len(next(iter(data.values()))[0])
    with netCDF4.Dataset(path, "w") as ds:
        ds.createDimension("station", len(codes))
        ds.createDimension("time", n_day)
        ds.createVariable("station_code", "i4", ("station",))[:] = np.array(codes)
        ds.createVariable("station_name", str, ("station",))[:] = np.array(names, dtype=object)
        ds.createVariable("time", "i4", ("time",))[:] = np.arange(D0, D0 + n_day)
        for name, typ in et.value_columns():
            small = typ == "int8"
            fill = FILL_B if small else FILL
            v = ds.createVariable(name, "i1" if small else "i2", ("station", "time"),
                                  fill_value=fill)
            v.set_auto_maskandscale(False)
            if name in SCALED:
                v.scale_factor = 0.1
            v[:, :] = np.array(data.get(name, [[fill] * n_day] * len(codes)))


def make_dist(out: Path, tmax=357) -> None:
    x = FILL
    two = {
        "tmax": [[tmax, x, x], [-5, 0, x]],
        "precip": [[0, x, x], [x, 125, x]],
        "tmax_q": [[8, FILL_B, FILL_B], [5, 8, FILL_B]],
        "precip_none": [[1, FILL_B, FILL_B], [FILL_B, 0, FILL_B]],
        "tmax_time": [[840, x, x], [x, 1439, x]],
    }
    make_nc(out / "years/2024.nc", [47662, 91], ["東京", "歌, 登"], two)
    make_nc(out / "stations/47662.nc", [47662], ["東京"], {k: v[:1] for k, v in two.items()})
    make_nc(out / "stations/91.nc", [91], ["歌, 登"], {k: v[1:] for k, v in two.items()})
    man = {"coverage": "2024-01-01..2024-01-03", "attribution": "出典", "license": "条件",
           "years": [{"path": "years/2024.nc", "year": 2024, "stations": 2, "bytes": 1,
                      "sha256": "0"}],
           "stations": [{"path": f"stations/{c}.nc", "code": c, "bytes": 1} for c in (91, 47662)]}
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), "utf-8")
    st = [{"code": c, "name": n, "kana": None, "prec_no": 44, "lat": 35.5, "lon": 139.5,
           "active": c == 47662, "first": "2024-01-01", "last": "2024-01-02",
           "path": f"stations/{c}.nc"} for c, n in ((91, "歌, 登"), (47662, "東京"))]
    (out / "stations.json").write_text(json.dumps({"stations": st}, ensure_ascii=False), "utf-8")


def read_csv(path: Path) -> pl.DataFrame:
    schema = {"date": pl.Date, "station_code": pl.Int32, "station_name": pl.String}
    for name, typ in et.value_columns():
        schema[name] = {"float64": pl.Float64, "int16": pl.Int16, "int8": pl.Int8}[typ]
    return pl.read_csv(io.BytesIO(gzip.decompress(path.read_bytes())), schema=schema)


def outputs(out: Path) -> dict[str, bytes]:
    return {p: (out / p).read_bytes() for p in
            ("years/2024.parquet", "stations/47662.csv.gz", "stations/91.csv.gz",
             "manifest.json")}


def test_values_types_and_csv_equals_parquet(tmp_path):
    make_dist(tmp_path)
    assert et.export(tmp_path, 60) == 0

    df = pl.read_parquet(tmp_path / "years/2024.parquet")
    assert df.columns == [c["name"] for c in et.COLUMNS]
    types = {"date": pl.Date, "int32": pl.Int32, "string": pl.String, "float64": pl.Float64,
             "int16": pl.Int16, "int8": pl.Int8}
    assert df.dtypes == [types[c["type"]] for c in et.COLUMNS]
    # 全部欠測の日（3 日目と、東京の 2 日目）は行がない
    assert df.select("date", "station_code").rows() == [
        (date(2024, 1, 1), 47662), (date(2024, 1, 1), 91), (date(2024, 1, 2), 91)]
    assert df["tmax"].to_list() == [35.7, -0.5, 0.0]
    assert df["precip"].to_list() == [0.0, None, 12.5]
    assert df["precip_none"].to_list() == [1, None, 0]
    assert df["tmax_q"].to_list() == [8, 5, 8]
    assert df["tmax_time"].to_list() == [840, None, 1439]
    assert df["sun"].null_count() == 3
    assert pl.read_parquet_metadata(tmp_path / "years/2024.parquet")["attribution"] == "出典"

    raw = gzip.decompress((tmp_path / "stations/91.csv.gz").read_bytes())
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
    assert raw.decode().splitlines()[1].startswith('2024-01-01,91,"歌, 登",-0.5,,,,')
    both = pl.concat([read_csv(tmp_path / f"stations/{c}.csv.gz") for c in (47662, 91)])
    assert both.sort("date", "station_code").equals(df.sort("date", "station_code"))

    assert not (tmp_path / "stations.csv").exists()

    man = json.loads((tmp_path / "manifest.json").read_text("utf-8"))
    assert man["years"][0]["path"] == "years/2024.nc"          # 今の鍵はそのまま
    assert [t["path"] for t in man["tables"]] == [
        "years/2024.parquet", "stations/91.csv.gz", "stations/47662.csv.gz"]
    for t in man["tables"]:
        assert t == et.entry_of(t["path"], (tmp_path / t["path"]).read_bytes())


def test_same_bytes_and_only_changed_sources_are_rebuilt(tmp_path):
    make_dist(tmp_path)
    et.export(tmp_path, 60)
    first = outputs(tmp_path)
    (tmp_path / et.STATE_NAME).unlink()                        # 控えを失って作り直しても同じ
    et.export(tmp_path, 60)
    assert outputs(tmp_path) == first

    mtimes = {p: (tmp_path / p).stat().st_mtime_ns for p in first}
    assert not et.pending(tmp_path)
    os.utime(tmp_path / "stations/91.nc", ns=(1, 1))           # 中身が同じなら作り直さない
    (tmp_path / "manifest.json").touch()
    assert et.pending(tmp_path)
    et.export(tmp_path, 60)
    assert all((tmp_path / p).stat().st_mtime_ns == mtimes[p]
               for p in first if p != "manifest.json")

    make_dist(tmp_path, tmax=361)                              # 東京の値だけ変わる
    et.export(tmp_path, 60)
    changed = {p for p, b in outputs(tmp_path).items() if b != first[p]}
    assert changed == {"years/2024.parquet", "stations/47662.csv.gz", "manifest.json"}


def test_budget_resumes_and_keeps_manifest_mtime(tmp_path):
    make_dist(tmp_path)
    os.utime(tmp_path / "manifest.json", ns=(10**18, 10**18))
    assert et.export(tmp_path, 0) == 3
    assert et.pending(tmp_path)
    assert et.export(tmp_path, 60) == 0
    assert not et.pending(tmp_path)
    assert (tmp_path / "manifest.json").stat().st_mtime_ns == 10**18


@pytest.fixture
def site(tmp_path, monkeypatch):
    import generate

    env = generate.make_env()
    dist, public = tmp_path / "dist", tmp_path / "public"
    make_dist(dist)
    monkeypatch.setattr(generate, "BASE", tmp_path)        # ストアは無いので NetCDF は作り直さない
    monkeypatch.setattr(generate, "DAILY_DIST", dist)
    monkeypatch.setattr(generate, "PUBLIC", public)
    return generate, env, dist, public / "data" / "daily"


def test_page_links_tables_and_updates_manifest_copy(site):
    generate, env, dist, out = site
    (dist / "stations" / "91.xlsx").write_bytes(b"PK")
    out.mkdir(parents=True)
    (out / "stations.csv").write_text("old")           # 2026-12-28 にやめた一覧は、公開の側からも消す
    generate.build_data_daily(env)
    html = (out / "index.html").read_text("utf-8")
    assert 'href="/data/daily/years/2024.parquet"' in html
    assert 'href="/data/daily/stations/91.xlsx"' in html and ".csv" not in html
    assert not (out / "stations.csv").exists()
    # 大きさと更新時刻が同じでも、中身が違う manifest は写し直す
    copy = out / "manifest.json"
    st = copy.stat()
    copy.write_text(copy.read_text("utf-8").replace("出典", "出展"), "utf-8")
    os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns))
    generate.build_data_daily(env)
    assert copy.read_bytes() == (dist / "manifest.json").read_bytes()


@pytest.mark.parametrize("trouble", ["no_polars", "crash", "hang"])
def test_netcdf_page_survives(site, tmp_path, monkeypatch, capsys, trouble):
    generate, env, _, out = site
    if trouble == "no_polars":
        (tmp_path / "fake").mkdir()
        (tmp_path / "fake" / "polars.py").write_text("raise ImportError('polars が無い')", "utf-8")
        monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fake"))
    else:
        script = tmp_path / "broken.py"
        script.write_text("import time; time.sleep(60)" if trouble == "hang"
                          else "raise SystemExit('こわれた')", "utf-8")
        monkeypatch.setattr(generate, "TABLES_SCRIPT", script)
        monkeypatch.setattr(generate, "TABLES_TIMEOUT", 1)
    generate.build_data_daily(env)
    html = (out / "index.html").read_text("utf-8")
    assert "/data/daily/years/2024.nc" in html and (out / "years" / "2024.nc").is_file()
    assert 'href="/data/daily/years/2024.parquet"' not in html
    assert "失敗" in capsys.readouterr().out


def test_download_tool_moved_to_custom_and_old_urls_are_forwarded(site):
    """前の /data/download/?station=… は /data/custom/ の同じ引数へ。一覧には、あるファイルだけを出す。"""
    generate, env, _, out = site
    generate.build_data_daily(env)          # 地点の CSV と日別の頁ができる
    (generate.BASE / "assets" / "js").mkdir(parents=True)       # 版を付けるために読むスクリプト
    for js in ("data-download.js", "xlsx-write.js", "download-page.js"):
        (generate.BASE / "assets" / "js" / js).write_bytes((SITE / "assets" / "js" / js).read_bytes())
    generate.build_data_download(env)
    data = out.parent
    page = (data / "download" / "index.html").read_text("utf-8")
    tool = (data / "custom" / "index.html").read_text("utf-8")
    assert 'location.replace("/data/custom/" + location.search + location.hash)' in page
    assert "<h2>気象データのダウンロード</h2>" in page and 'id="dl-save"' in tool
    assert 'href="/data/custom/"' in page and 'href="/data/daily/"' in page
    assert "/data/normals/" not in page and "/data/amedas/" not in page      # 無い物には、つながない
    assert generate.station_data_links(91)[0][1] == "/data/download/#station=91"


def test_download_page_lists_only_the_files_that_exist(tmp_path):
    """リンクは HTML に書く。無い月は押せない形、無い形式の列は出さない。"""
    from weatherlib import download_page
    data = tmp_path / "data"
    for rel in ("daily/months/2024-01.nc", "daily/months/2024-01.xlsx", "daily/months/1994-07.nc",
                "daily/years/2024.nc", "daily/stations/91.nc", "stations.json"):
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_bytes(b"x" * 3000)
    years = {str(y): {"elements": {"tmax": 2, "precip": 3}} for y in (1994, *range(2015, 2025))}
    (data / "daily" / "months" / "index.json").write_text(json.dumps({"years": years}), "utf-8")
    (data / "daily" / "stations.json").write_text(json.dumps({"stations": [
        {"code": 91, "name": "歌, 登", "kana": "ウタノボリ", "active": False, "first": "1994-07-01", "last": "2024-01-31"},
        {"code": 92, "name": "ファイル無し"}]}), "utf-8")
    ctx = download_page.context(tmp_path)
    assert [y["year"] for y in ctx["recent"]] == list(range(2024, 2014, -1))
    assert [(t, [y["year"] for y in v]) for t, v in ctx["decades"]] == [("1990年代", [1994])]
    first = ctx["recent"][0]
    assert first["months"][0]["xlsx"] == {"url": "/data/daily/months/2024-01.xlsx", "size": "3KB"}
    assert first["months"][1]["nc"] is None and first["nc"] and first["temp"] == 2 and first["sun"] == 0
    assert ctx["has_xlsx"] and ctx["ten_minute"] == []
    assert [r[:2] for r in ctx["stations"]] == [[91, "歌, 登"]] and ctx["stations"][0][8] is None
    assert [o["title"] for o in ctx["others"]] == ["観測所の一覧"]
