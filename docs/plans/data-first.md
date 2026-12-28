# データの提供を中心にする: 平年値、/data/ の入口、AI から使いやすくする（設計）

## 2026-12-28 の見直し（先に読む。下の本文より優先）

- `/data/view/`（J-4）は作らない。同じ日に作った `/data/download/` が、選ぶ・見る・保存するを受け持つ。
  地点のページと雨温図の「この地点のデータ」は、`/data/download/?station={番号}` へつなぐ。
- 列の定義は `export_tables.py` の `COLUMNS` と `STATION_COLUMN_DOCS` にもうある。`weatherlib/datasets.py` はそれを使う（書き写さない）。
- **期間と地点数は、項目ごとに実物から数えて書く。** 雨だけの約 370 地点と日照は、2026-08-20 から後しか無い
  （夜間の取得で埋めている途中。jma-three-pages.md）。「1,342 地点、1880 年〜」とまとめて書かない。
- 時別は R2（`https://data.time-j.net/hourly/`）に置く。`WEATHER_HOURLY_BASE` があるときだけ、一覧と説明に出す。
- **既定の Python（urllib）が 403 になる件は、weather.time-j.net では規則で直せない。** Pages につないだドメインは、
  こちらのゾーンのあとに pages.dev のゾーンでもう一度調べられ、そちらは設定を変えられない
  （https://developers.cloudflare.com/waf/tools/browser-integrity-check/ 。2026-12-28 に規則を入れて確かめた）。
  プログラム向けのファイルは R2 の `data.time-j.net` からも出す。相対の場所は同じにする（`daily/…`、`normals/…`）。
  ファイルの URL は 1 か所の設定（`WEATHER_DATA_BASE`）で切り替えられるように作る。
  R2 は Range にも応じるので、DuckDB などが必要な所だけ読める。


2026-12-28。設計: Opus（Weather アプリ開発）、実装: Sonnet。

## 方針（利用者の決定、2026-12-28）

- 「weatherの今後については、データの提供を中心に考えればいいのでは。こういうページを作るのは、AIがすぐできる。
  でも、データを取得するのがネック。ネックを解消するのがソフトウェア開発者の仕事だと思うので」
- 「基本的なデータの表示はできるようにして。そして、AIフレンドリーにしたらいいと思う」

ここから決めたこと:
- 主役はファイル。ページは「このデータでこう作れる」という見本と、中身を確かめる場所。
- 読み手は 3 種類。人（表計算まで）、プログラム、AI（人に頼まれて探し、読み、コードを書く）。
  AI がこのサイトだけを見て、正しい URL・単位・欠測の扱い・出典の書き方にたどり着けることを目標にする。
- アプリの新機能（当たり比べ）は止める。Flet と nc4rs の移行は、動かし続けるために済ませる。

## 今の問題（2026-12-28 に本番で測った）

1. **pandas で URL を直接読むと 403 になる。** Cloudflare が既定の `Python-urllib/…` を断っている（error 1010）。
   `pd.read_csv(url)` はこれに当たる。requests・httpx・DuckDB・curl・主な AI の巡回は通る。
   → 直すのは Cloudflare の設定（下の「本人の操作」）。例には User-Agent を付ける書き方も載せる。
2. `/data/` は 404。データへの道は、トップのカード 1 枚だけ。地点のページや雨温図からの道が無い。
3. 平年値は手元（`master/normals/`）にあり、ページにも出しているのに、ファイルで配っていない。
4. 機械向けの説明が無い。llms.txt、schema.org の Dataset、列の定義を機械が読める形、どれも無い。
5. Pages は Range に応じない（全体を 200 で返す）。1 ファイルを丸ごと取って困らない大きさにする。

---

## J-1. 定義は 1 か所（`weatherlib/datasets.py`）

データセットごとに、次を Python のデータとして持つ。ページ・catalog.json・llms.txt・Markdown・JSON-LD は、
すべてここから作る。**書き写した説明は必ずずれる**ので、手で 2 度書かない。

- id、題、1 文の説明、期間、地点数、更新の頻度と時刻、ファイルの型（URL の形・形式・1 つの大きさの目安）
- 列: 名前、型、単位、意味、欠測の表し方、注意
- 気を付けること（例: 移転や測器の交換で値の続き方が変わる、品質 4 以下は統計に使わない）
- 出どころの URL、加工の内容、出典の書き方の例、利用条件
- 動かして確かめた例（pandas・DuckDB）
- 期間・地点数・大きさ・最終更新は、生成のときに実物から入れる

データセット:

| id | 中身 | 場所 | 状態 |
|---|---|---|---|
| `daily` | 日別値、1880 年〜 | `/data/daily/` | 配布中（表のファイルを追加中: daily-tables.md） |
| `normals` | 平年値 1991–2020（月・年・日） | `/data/normals/` | J-2 で新設 |
| `normals-hourly` | 時刻別の気温の平年（**当サイトの計算**） | `/data/normals/hourly.parquet` | J-2 で新設 |
| `amedas-10min` | 10 分値と毎正時の値、2026-08 後半〜 | `/data/amedas/` | 配布中 |
| `latest` | いまの値（10 分ごと） | `/data/amedas-latest.json` | 配布中。説明が無い |
| `stations` | 観測所の一覧と番号の対応 | `/data/stations.csv`・`.json` | J-3 で新設 |
| `hourly-temp` | 気温の時別値 1991–2020、約 911 地点 | `/data/hourly-temp/` | J-6（後の段） |

## J-2. 平年値（`/data/normals/`、`export_normals.py`）

元は `master/normals/{code}.json`（気象庁の平年値 ZIP から。値は 0.1 単位、品質が基準未満は null）。

| ファイル | 1 行 | 列 |
|---|---|---|
| `monthly.csv` | 地点 × 月 | station_code, station_name, month, tavg, tmax, tmin, precip, sun |
| `annual.csv` | 地点 | 同じ（month 無し） |
| `daily.parquet`・`daily.csv.gz` | 地点 × 月日 | station_code, station_name, month, day, tavg, tmax, tmin, precip, sun |
| `hourly.parquet` | 地点 × 月日 | station_code, station_name, month, day, h01〜h24 |

- 単位は ℃・mm・時間。小数 1 桁。欠測は空欄か null。元に無い要素の列は残して空にする。
- 列の名前は `daily` データセットとそろえる。結び付けて「平年差」をすぐ出せるようにするため。
- 2 月 29 日は、元に値があれば出し、無ければ行を作らない。作らないときは、そう書く。
- `hourly.parquet` は**気象庁の平年値ではない**。題・説明・ファイルのメタデータのすべてに
  「当サイトが時別値から計算した推定」と書く。h24 は翌日 0 時の値。計算の説明（data-acquisition.md §6・§7）を要約して載せる。
  `master/normals_hourly/` にある地点だけ（数は実物から）。
- 平年値は 10 年に一度しか変わらない。元の mtime で変わったときだけ書き出し、生成のたびに走らせない。

## J-3. 観測所の一覧（`/data/stations.csv`・`stations.json`）

つまずきやすいのは番号。同じ場所に、統計の番号（官署 5 桁・アメダス 4 桁）、アメダス番号、etrn の番号がある。

- 列: station_code, amedas, name, kana, romaji, pref, lat, lon, alt, type, active, first, last,
  has_daily, has_normals, has_normals_hourly, page（このサイトの地点のページ）, jma_url（気象庁の元の頁）
- `station_changes.csv`: 番号が変わった記録（amedas_log）。station_code, amedas, valid_from, valid_to。
- `daily/stations.json`（アプリが読む）は、そのまま残す。

## J-4. 見る（基本的な表示）

### `/data/view/` 地点と期間を選んで、見て、持ち帰る

気象庁の「過去の気象データ・ダウンロード」でする事の、基本の部分をファイルだけで出来るようにする。

- 地点を探す（漢字・かな・ローマ字・番号）、年か期間を選ぶ → 日別の表とグラフ、期間のまとめ
  （平均・最高・最低・合計と、その日）、平年との差。
- 「この期間を CSV で保存」。ブラウザの中で作る。サーバーの処理は無い。
- URL に選んだ内容が入る（`/data/view/?station=47895&from=1994-07-01&to=1994-08-31`）。
  人にも AI にも、そのまま渡せる。
- 読むのは `stations/{code}.csv.gz` と平年値。`.gz` はブラウザの `DecompressionStream` で開く。
- 品質が足りない値には印を付け、まとめに入れない（サイトの決まりと同じ）。
- スクリプトが動かなくても、使うファイルの URL は読めるようにする。

### 今あるページから

- 地点のページ（`/stations/jp/{地点}/`）と雨温図（`/climate/chart/{地点}/`）に、
  「この地点のデータ」の枠を置く。日別 CSV・平年値・見る（上の頁）への道。
- 雨温図は、その場で「この表を CSV で」保存できるようにする。

## J-5. 入口と、AI・機械向け

### `/data/`

データセットの一覧。1 つごとに、何か・期間・地点数・形式・更新・大きさ・見本 5 行。
「何をしたいか」からの早見（1 地点の昔の気温 → …、全国の 1 年 → …、平年と比べる → …、いま → …）。
ヘッダーのメニューとトップにも「データ」を出す。

### 機械が読むもの（どれも J-1 から作る）

- `/llms.txt`: このサイトは何か、データセットと URL、番号の決まり、欠測と品質、出典の書き方、
  「防災の判断には使わない」、詳しくは catalog.json と各 `.md`。短く、1 回で読み切れる長さ。
- `/data/catalog.json`: 上の定義のすべて。`schema_version` と、データセットごとの最終更新・期間・大きさ。
  止まっているかどうかもここで分かる。
- 各データセットの `.md`（`/data/daily/index.md` など）。ページと同じ中身で、飾りが無いもの。
  HTML から `<link rel="alternate" type="text/markdown">` で指す。
- 各ページに schema.org の `Dataset`（JSON-LD）。Google のデータセット検索にも載る。
- `/data/station/{code}.json`: 1 地点を 1 回で読める小さなファイル。観測所の情報、月別の平年値、直近 30 日、
  日別の記録（最高・最低・日降水量の上位とその日）、ファイルの URL。対話の AI は大きな Parquet を開けないので、
  これが答えの元になる。記録の計算は、サイトの統計と同じ決まり（品質）で行う。
- robots.txt に、AI の巡回を断らないことと sitemap の場所を書く（今も断っていない）。

### 約束（`/data/` に書く）

- URL と列の名前は変えない。列は足すことはあっても、消さない・意味を変えない。
- 変えるときは、`/data/` の「変更の記録」に書き、catalog.json の版を上げる。
- 値は、気象庁の訂正と月次の確定で変わることがある（いつ変わりうるかを書く）。

### 使われているかを測る

ファイルは解析のスクリプトを通らないので、今は数えられない。
ページ側のクリック（`kaiseki.event("data", 種類)`）はすぐ足す。
ファイルの取得の数は、Cloudflare の分析で見られる範囲を本人に見てもらう。個別の追跡は入れない。

## J-6. 後の段（この設計では作らない）

1. **気温の時別値 1991–2020**（`hourly-temp`）。10 月に 3 晩かけて obsdl から取った約 300 MB が deb2 にある。
   30 年分の時別値をまとめて配る所は、ほかに見当たらない。いちばん「取るのがネック」のデータ。
   地点ごとの Parquet（約 300 KB × 911）なら Pages に載る。品質と均質番号の列も付ける。
   J-1〜J-5 が出てから、deb2 の実物の状態を確かめて作る。
2. 湿度・風・気圧・積雪などの過去の値。気象庁から新しく取る必要がある。量と時間を見積もって、本人が決める。
3. 10 分値の早い提供（いまは半月ごと。気象庁に残っている 9 日と、まとめるまでの間が空く）。

---

## 本人の操作（Cloudflare）

> weather.time-j.net には効かない（上の見直し）。`data.time-j.net` のための規則として残す。

`/data/*` だけ、ブラウザの検査（Browser Integrity Check）を切る。
Cloudflare の weather.time-j.net のゾーン（time-j.net）→ Rules → Configuration Rules → 作成:
- 条件: ホスト名が `weather.time-j.net` で、URI パスが `/data/` で始まる
- 設定: Browser Integrity Check を Off

静的なファイルだけなので、外しても守りは変わらない。ほかのページはそのまま。
確かめ方: `python3 -c "import urllib.request as u; print(u.urlopen('https://weather.time-j.net/data/daily/stations.json').status)"` が 200。

## 順番と上限

J-1 → J-2・J-3 → J-5 → J-4。daily-tables.md の実装を取り込んでから始める。
増えるファイル: 平年値 5、観測所 3、`.md` と一覧で約 10、`station/{code}.json` 約 1,342。
日別の表の約 1,500 と合わせても、Pages の 20,000 に収まる見込み。実数を `build_site.py` の点検で確かめる。
10 分ごとの公開を遅くしない（重いものは元が変わったときだけ、別のプロセスで、失敗しても公開を止めない）。

## 確かめ方

- 値: 平年値を気象庁の表示と突き合わせる（東京・徳島・札幌と、官署でない 1 地点）。
- 例: 載せたコードを全部、本番と同じ振る舞い（Range 無し）の手元のサーバーで動かす。
- **AI で試す**: 何も知らない AI に、トップの URL だけを渡して 5 つ頼む。
  1. 徳島の 1 月の平年の最低気温は
  2. 1994 年 7 月に東京で 35 ℃を超えた日数
  3. 札幌の 2025 年の月平均気温を平年と比べる
  4. 観測所番号 4 桁と 5 桁の違い
  5. このデータを記事に使うときの出典の書き方
  正しく答えられ、間違った URL を作らないこと。だめなら説明を直す。
- 375px ではみ出さない。明暗どちらの配色でも読める。
