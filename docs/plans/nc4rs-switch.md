# NetCDF の読み書きを nc4rs に切り替える（設計）

## 2026-12-28 の見直し（先に読む。下の本文より優先）

本物のデータで試した結果:

- **書き出しの呼び方が違っていた。** `ds.to_netcdf(engine="nc4rs")` は xarray が受け付けない
  （`unrecognized engine for to_netcdf`）。書くときは `nc4rs.to_netcdf(ds, path, encoding=…)` を使う。
  読むときの `xr.open_dataset(path, engine="nc4rs")` は、そのままでよい。
- 段 1: ECMWF の 1 ステップ（24 時間予報、24 パート）を両方で書き、両方で読んだ。4 通りとも全パートが `identical`。
  書く時間は 6.64 秒 → 2.52 秒、大きさは 193.9 MB → 191.5 MB。
- 段 2 の読み込み: 配布ファイル `years/1950.nc`・`years/2024.nc` の全 19 変数が、値・型・欠測とも一致。
  アプリの `observation_archive._read_years` も同じ結果になった。
- 段 3 の下調べ: `netcdf-c-issue/repro.c` のファイルを、nc4rs は正しく読む（netCDF4 は誤る）。
- まだ試していない: 配布ファイルの書き出し（段 2 の後半）、ストアへの追記（段 3）。


## 2026-12-28 の実装（段 1・2）で分かったこと

切り替えたのは読み込みと、アプリの手元のキャッシュの書き出し。**外に配るファイルの書き出し
（予報パック・`export_dist.py`・`pointdaily.py`・`fetch_amedas_mirror.py`）は netCDF4 のまま。**
nc4rs 0.1.0 で書くと、netCDF4 から見て今と同じファイルにならないため。

1. 文字の属性が終端の NUL のぶん 1 バイト長い（`nc_inq_attlen` が 4 になる。Python の netCDF4 と
   xarray と ncdump は落として見せるが、C・Fortran の読み手には見える）。
2. 変数を作った順が残らない（netCDF4・ncdump では名前順に並ぶ）。
3. 全体属性を 2 回書くと `duplicate attribute`（`write_period_hourly` の `title` がこれに当たる）。

ほかに合わせる必要がある点: ASCII でない文字の属性は、netCDF4 は NC_STRING で書く。nc4rs では
`[文字列]` を渡すと同じになる。`xarray` 経由のパックは `chunksizes` を渡さないと区切りが変わる。

```python
with nc4rs.Dataset("t.nc", "w") as ds:
    ds.title = "abc"      # nc_inq_attlen: netCDF4 で書くと 3、nc4rs で書くと 4
    ds.title = "abc"      # OSError: invalid definition: duplicate attribute 'title'
```

1 と 2 は 0.1.1 で直った。予報パックは 0.1.1 以上で書く（`services/netcdf_io.py` の `PACK_MIN_VERSION`）。

読み込みで遅くなる所もある: ミラーの気圧面をまとめたキャッシュ（無圧縮・約 250MB）は、開くのに
netCDF4 が 8ms、nc4rs が 150ms。
- **nc4rs 0.1.1（2026-12-28 公開）で、書き出しの違い 2 点が直った。** 文字の属性の長さと、変数の並び。
  本物の予報（土壌の 1 パート、4 層 × 721 × 1440 × 2 変数）を両方で書き、並び・形・チャンク・属性・値がすべて一致した。
  予報パックは 0.1.1 以上が入っていれば nc4rs で書く。無い環境と古い版では netCDF4 で書く。
- **サイトの配布ファイル（日別・月ごと・平年値など）は netCDF4 で書き続ける。** nc4rs にすると中身は同じでも
  バイト列が変わり、約 3,300 本を全部上げ直すことになる。急ぐ理由が無いので、段 3 と一緒に考える。

2026-12-17。設計: Opus（Weather アプリ開発）、実装: Sonnet（Weather アプリ実装）。

## 経緯

- nc4rs 0.1.0 が PyPI に出た（2026-12-17、aiai-tools 管理者の報告）。
  - 中身: netcdf-rust 0.13.0 に、速くする直し（圧縮の並列化・unshuffle）を足した物。
  - wheel: Linux（x86_64・aarch64）・macOS・Windows、Python 3.10 以上。
  - xarray の `engine="nc4rs"` で読み書きできる。読むと、チャンクと圧縮の設定が encoding に入る。
  - 速さ: ECMWF 0.25° の 1 ステップを xarray から圧縮して書く時間が、
    地上で 1.15 → 0.53 秒、気圧面で 4.92 → 2.11 秒。
- 約束（2026-10-14 から）: weather の観測の保管と予報の書き出しは、PyPI に出てから切り替える。
- 利用者: NetCDF-4 の件を「すすめていって」。
- 切り替えるわけ:
  - 速くなる。
  - C の libnetcdf の不具合を避けられる。unlimited 次元が 2 つの変数で書き込み済みの範囲を越えて読むと、値がずれる不具合で、今は `normalize_extents` で避けている。Unidata に報告する予定（`docs/plans/netcdf-c-issue/`）。
  - 配布版から C の依存を 1 つ減らせる。

## 段階（危ない物ほど後にする）

| 段 | 何を | 危なさ | 戻せるか |
|---|---|---|---|
| 1 | 予報パックの書き出し（`tools/publish_forecast.py`）と、アプリがパックを読む所（`forecast_service.py`） | 小さい。パックは 1 ランごとに作り直す | 戻せる。次のランで元に戻る |
| 2 | アプリの観測の読み込み（`services/observation_archive.py`）と、サイトの配布ファイルを作る所（`export_dist.py`・`pointdaily.py`・`fetch_amedas_mirror.py` の書き出し） | 中くらい。配布ファイルの形が変わると、読む人に響く | 戻せる。次の生成で元に戻る |
| 3 | 観測ストア（`weatherlib/ncstore.py`。read-modify-write、unlimited 次元 2 つ、`store.lock`） | 大きい。作り直せないデータ | 写し（hikae/）から戻す |

**今回は段 1 と段 2。** 段 3 は、段 1・2 を本番で 2 週間ほど動かしてから、別の設計にする。

## 段 1: 予報パック

- `tools/publish_forecast.py` の `ds.to_netcdf(tmp, format="NETCDF4", encoding=pack_encoding(ds))` を
  `nc4rs.to_netcdf(ds, tmp, encoding=pack_encoding(ds))` で書く。
  - `pack_encoding` の int16 パッキング（scale_factor・add_offset）、zlib、チャンクが、そのまま効くことを確かめる。
- アプリの `forecast_service.py`:
  - パックを読む `xr.open_dataset` を `engine="nc4rs"` にする。
  - キャッシュを 1 つにまとめて書く所（`merged.to_netcdf`）も、同じ engine で書く。
- 依存: `environment.yml`・`pyproject.toml`・`desktop/pyproject.toml`・Windows のワークフローに
  `nc4rs==0.1.0` を足す。
  - netCDF4 は、段 3 が済むまで残す（観測ストアと、比べる試験で使うため）。
- 確かめ方:
  - 同じ GRIB から、netCDF4 と nc4rs の両方でパックを作る。
  - 両方を両方の engine で読み、xarray の `identical` で、値・座標・属性が一致することを確かめる。
    - 10 月の試しでは 23/23 パートで一致した。座標の属性の直しの後で、もう一度確かめる。
  - アプリで、パックからの天気図（mirror の取り元）が前と同じに出ること。
  - 時間とファイルの大きさを、前後で比べて報告する。

## 段 2: 観測の読み込みと配布ファイル

- `observation_archive.py`: `netCDF4.Dataset(p)` で読んでいる所を、nc4rs の `Dataset` にする。
  - nc4rs は netCDF4 に近い使い方ができる。
  - 品質コード、`set_auto_mask` 相当の扱い（欠測の NaN 化）、scale_factor が、今と同じ結果になること。
- 配布ファイルを書く所（`export_dist.py`・`pointdaily.py`・`fetch_amedas_mirror.py`）:
  - nc4rs で書き、**netCDF4（C の libnetcdf）でも読める**ことを確かめる。
  - 配布ファイルは、外の人が netCDF4 や xarray で読む。ここが崩れると困る。
  - 書き終えてから名前を替える今の方式は、そのまま。
  - `fetch_amedas_mirror.py:388` の「scale_factor 付きの変数へ代入すると、netCDF4 が値を scale_factor で割る」扱いが、
    nc4rs でも同じかを確かめる。違えば、どちらでも同じ値になる書き方にそろえる。
- 確かめ方:
  - dev のテストデータで、変更の前後に作った配布ファイルを両方の engine で読み、すべての変数で一致すること。
  - アプリの「観測」タブの数字が、前後で一致すること。
  - サイトの dev 生成が通り、`check_legacy_urls.py` が前と同じ結果であること。

## 共通

- 試験: `tests/` と `WeatherStatic/tests/`。
  - nc4rs と netCDF4 で書いた物を、たがいに読み比べる試験を足す。
  - 2 つの unlimited 次元で、書き込み済みの範囲を越えて読む場合（`test_nc_read_bug.py` の作り物）を nc4rs で読み、正しく fill になることも確かめる。段 3 の下調べを兼ねる。
- deb2 への反映（pull）と、cron で動く物の切り替えは、本人の操作。
  - 段 1 は予報の公開の cron、段 2 は 10 分ごとの公開に効く。
  - 反映した後の最初の回の記録（logs/）を、Opus が読んで確かめる。
- 不具合が見つかったら、「aiai-tools管理者」に知らせる（再現の最小の例を付けて）。
- コミットと push は、本人の指示があってから。
