# 気象庁の日別値を、表のファイル（Parquet・CSV）でも配る（設計）

2026-12-28。設計: Opus（Weather アプリ開発）、実装: Sonnet。

## 経緯

- 利用者の言葉（org 計画広報担当の伝言、2026-12-03）: 「APIも必要ないです。」「ファイルベースで十分です」
  「データをとって公開すれば負荷が減るからいいのでは」。
- `/data/daily/` は、もう 1880 年からの日別値を NetCDF で配っている。気象庁へ新しく取りに行かない。
  足りないのは、pandas・DuckDB・Excel・Microsoft Fabric の人がそのまま読める形。
- 使い道の 1 つは、Zenn の Microsoft Fabric の記事コンテスト（2027-01-11 まで）。

## 出すもの（`dist/daily/` に足す。NetCDF はそのまま残す）

| ファイル | 中身 | わけ |
|---|---|---|
| `years/{yyyy}.parquet` | 全地点 × 1 年、1 行 = 1 地点 1 日 | DuckDB・Fabric・pandas が URL のまま読める。同じ物を CSV にすると 1 年で 25 MiB（Pages の上限）を超える |
| `stations/{code}.csv.gz` | 1 地点 × 全期間 | pandas と DuckDB は .gz のまま読む。Excel は展開すれば開ける。生の CSV だと合計が 1 GB を超え、毎日の公開が重い |
| `stations.csv` | 地点の一覧（stations.json と同じ中身） | 結び付けて使うため |

列（両方で同じ名前・同じ順）:
`date`（Parquet は Date 型、CSV は YYYY-MM-DD）、`station_code`、`station_name`、
`tmax`、`tmin`、`tavg`（℃）、`precip`（mm）、`sun`（時間）、
`tmax_time`、`tmin_time`（0 時からの分）、`tmax_q`、`tmin_q`、`tavg_q`、`precip_q`、`tavg_count`、`precip_none`。
- 値は物理量（0.1 を掛けた後）。CSV は小数 1 桁。欠測は Parquet で null、CSV で空欄。
- CSV は UTF-8（BOM なし）、LF、1 行目が列名。注釈の行は入れない（読むときの邪魔になる）。
  出典と利用条件は、頁・stations.json・manifest.json と Parquet のメタデータに書く。
- 地点の座標などは入れない（stations.csv と結ぶ）。
- その地点・その日の MAIN（tmax・tmin・tavg・precip）と sun が全部欠測の行は落とす。

## 作り方 `WeatherStatic/export_tables.py`（新規）

- 観測ストアではなく、`export_dist.py` が書いた NetCDF から作る。値の決まりを 1 か所に保つため。
- **NetCDF の配布を巻き添えにしない。** `generate.py` の `build_data_daily` から別のプロセスで呼び、
  失敗しても、ライブラリが無くても、NetCDF と頁はそのまま出す（1 行知らせるだけ。cron の公開を止めない）。
- 変わったものだけ作る。元の .nc の sha256 を `dist/daily/.tables.json` に控え、同じなら飛ばす。
  1 つ書くごとではなく、まとまりごとに控える（途中で止まっても続きから）。
- 同じ中身なら同じバイト列にする（gzip の mtime を 0 にする、生成時刻を入れない）。
- 書いてから名前を替える。
- Parquet は polars で書く（environment.yml にある）。pyarrow は足さない。zstd。
- `manifest.json` に、各ファイルの path・bytes・sha256 を足す（今の鍵は変えない。アプリが読んでいる）。
- 初回は全部作るので長い。時間を測って報告する。2 回目は数秒で終わること。

## 頁（`templates/data/daily.html`、`/data/daily/`）

- 題を「日別の観測データ（NetCDF・Parquet・CSV）」にする。
- 上のほうに「読み方」を置く。pandas・DuckDB・Python での年をまたぐ読み方・Excel。
  例は実際に動かして確かめたものだけを載せる。
- 年と地点の一覧に、Parquet・CSV へのリンクを足す。無いファイルにはリンクを張らない。
- 書くこと: 列の表、品質情報の意味、地点の移転や測器の交換で値の続き方が変わりうること、
  出典の書き方の例（公共データ利用規約 第 1.0 版、「加工して作成」）、毎日更新。
- `_headers` に Content-Type と CORS（Parquet は `application/vnd.apache.parquet`、
  csv.gz は `application/gzip`。**Content-Encoding は付けない**。付けると受け手が勝手に展開して壊れる）。
- `description` を書く（検索と共有のため）。

## 上限

Pages は 1 配置 20,000 ファイル、1 ファイル 25 MiB。増えるのは約 1,500 ファイル。
`build_site.py` の点検で止まらないことを、実データの数を見積もって確かめる。

## 試験 `tests/site/test_export_tables.py`

- 作り物の NetCDF から作り、値・欠測・列の順・型が合う。Parquet と CSV の値が同じ。
- 2 回流してバイト列が同じ。元が変わったものだけ作り直す。
- polars が無いふりをしても `build_data_daily` が NetCDF の頁を出す。
