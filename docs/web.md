# サイトの構成（個人開発気象統計）

3,132 ページ・112MB の静的サイト。Cloudflare Pages に置く。
運用手順は [operations.md](operations.md)。

## 誰のためのサイトか

**恐らく自分専用。** 普通の人にはデスクトップ版（AIseed Weather）を勧める
（`/App/` がその案内）。サイトを公開したままにしておくのは、

- 「気象庁の観測をどこまで個人が扱えるか」の実証であること
- 裏で動く収集の仕組みが、**アプリの読む R2 のデータも作っている**こと
  （サイトを止めてもデータ基盤は止められない）
- **アプリの文書の置き場**であること（`/App/` が紹介、`/App/Develop/` が
  開発マニュアル。内容の正本はリポジトリの README / AGENTS / CLAUDE で、
  ページはその写し）

の 3 つによる。閲覧者の多寡は設計の前提にしない。

## 何を載せて、何を載せないか

**気象庁の観測データだけ**を扱う。予報は載せない。予報業務には気象業務法の
許可が要るため。警報・注意報などの防災情報も扱わない。

出典表示は全ページのフッタに入る（`templates/_layout.html`）:

> 個人が開発・運用している非公式サイトです。気象庁の観測データを加工して
> 掲載しています（出典: 気象庁ホームページ）。**警報・注意報などの防災情報は
> 扱っていません。**

デスクトップ版（AIseed Weather）はこの制約を受けない。利用者が自分で
データ源を選び、自分の手元で取得・生成するため。予報を見たい人は
デスクトップ版を使う。

### 数値予報の地図を公開するとき（`WEATHER_CHARTS_BASE` を設定したとき）

上の「予報は載せない」は、次の方針に変わる（利用者の判断、2027-01-01。
[plans/forecast-map-web.md](plans/forecast-map-web.md)）:

> 独自の予報はしない。発表された予報と数値予報の結果を、変えずに出どころを付けて載せる。

警報・注意報などの防災情報を扱わないことは変わらない。`generate.py` は、設定があるときだけ
`/forecast/` のページとメニューを作り、`/forecast` の転送を外し、`/about/`・フッター・
`/gfs-guide/`・`/app/forecast/`・`llms.txt` の文を差し替える。設定が無ければ出力は前のまま。

## ページの構成

**URL はすべて小文字**（下の「旧サイトの URL との互換」）。

| URL | 数 | 内容 | 作る人 | 更新 |
|-----|----|------|--------|------|
| `/` | 1 | いまの日本（動画のように場面が切り替わる: 全国の地図 2 場面（今の気温 → 今の気温の平年差。沖縄・奄美は差し込み図） → 都市めぐり（1: 実測の今の気温と今日ここまでの最高・最低 → 2: 気象庁の天気予報（文は発表のまま）と最高・最低 → 3: その日の服装（絵）と傘） → 全国のようす。2・3 ページ目は気象庁の府県天気予報の発表時刻で切り替える: 5 時発表からは今日、17 時発表からは明日（0 時を過ぎたら今日）。予報の変更は防災情報 XML のフィード（fetch_data.py の update_forecast）で 10 分ごとに拾う。地図の平年は時別の平年値（master/normals_hourly/、build_hourly_normals.py。主要 10 都市。ほかの官署は近い都市の日変化の形を借りた推定。weatherlib/hourly_normals.py）で、無ければ平年差の場面は出さない。設定はブラウザに保存）・このサイトでわかること（案内のカード）・主要都市の今日の記録（広い画面だけ） | generate | 10 分 |
| `/temperature/…` | 4 | 今日の最高・最低（主要都市／各地） | generate | 毎時 |
| `/summer/…` `/winter/…` | 8 | 暑さ・寒さのランキングと日数一覧（今年・今季） | generate | 毎時 |
| `/summer/…/{年}` `/winter/…/{年}` | 8 × 年 | 過去の年の同じページ（1991 年〜＝今の平年値の期間から。冬は寒候年。各ページに前後の年のリンクと年の一覧。それより古い年の URL は 404.html のスクリプトで今年・今季のページへ） | generate（`build_past_seasons`） | 年のデータが変わったとき |
| `/temperature/summerday/{a〜d}{年月日}` | 枠 1 | その日の猛暑日などの地点（任意の日） | generate（枠）＋ ブラウザ | データは毎時 |
| `/temperature/summermonth/{a〜d}/{月}` | 枠 1 | 月の日ごとの地点数（2010 年〜） | 同上 | 同上 |
| `/temperature/winterday/{a〜c}{年月日}` | 枠 1（日と共用） | その日の冬日（a）・平均気温 0℃未満（b）・真冬日（c）の地点。気温の低い順 | 同上 | 同上 |
| `/temperature/wintermonth/{月}`・`/temperature/wintermonth1/{月}` | 枠 1（月と共用） | 月の日ごとの地点数。wintermonth は冬日と平均気温 0℃未満の 2 表、wintermonth1 は真冬日（旧サイトと同じ分け方） | 同上 | 同上 |
| `/monthly/monthly(l)/{年月}` | 枠 1 | 月の平均気温のランキング（任意の月） | 同上 | 同上 |
| `/climate/chart/{地点}` | 896 | 雨温図（平年値の気温と降水量） | generate | 毎時 |
| `/stations/jp/{地点}` | 896 | 地点別の気候値・30 日推移・平年値 | generate | 毎時 |
| `/stations/jp/{地点}/{月}` | 枠 896（地点ごと） | 月を中心に前後 1 か月の日ごとの最高・最低気温（旧サイトの同じ URL）。濃い線は期間が始まっている一番新しい年、薄い線はその前の 7 年（スマートフォンの幅では出さない）、点線は日別平年値。地点ごとの枠 `/stations/jp/{地点}/month/` に 8 年分の日別値と平年値を埋め込み、`_redirects` の 200 で月の URL のまま返す。月は `assets/js/station-month.js` が URL から読んで描く（月の数だけ作ると 1 万ページを超え、Pages の上限に近づくため） | generate（`build_stations`） | 毎時 |
| `/monthly/…` | 26 | 月別気温（観測値・平年値） | generate | 毎時 |
| `/precipitation/` | 1 | 降水量ランキング | generate | 毎時 |
| `/status/temperature/` `/wind/` `/precipitation/` `/snow/` | 4 | 実況（10 分値）。上に全地点の地図（気温、風速と風下の線、前 1 時間・前 24 時間の降水量、積雪深。配色はアプリのアメダスの地図と同じ。点から地点のページへ。weatherlib/stationmap.py・templates/status/_map.html）。地図の上に「自分の地点」のカード（最大 10 地点。localStorage の my-stations-v1 にアメダス番号を保存し、どこにも送らない。値は /data/amedas-latest.json、開いたままでも 10 分ごとに読み直す。地図の点と表の行も目立たせる。assets/js/mystations.js・templates/status/_mine.html。地点のページ /status/station/・/stations/jp/ に「自分の地点に入れる」ボタン） | generate_status | 10 分 |
| `/status/station/{地点}` | 1,287 | 地点別の 10 分値 | generate_status | 10 分 |
| `/status/records/` | 1 | 観測史上 1 位の更新状況 | generate_status | 10 分 |
| `/status/lab/` | 1 | Python グラフ工房（ブラウザ内 Python） | generate_status | 10 分 |
| `/data/amedas-latest.json` | 1 | 全地点の最新の値（気温・今日の最高最低と時刻・風向風速・前 1/24 時間降水量・積雪）。自分の地点のカード用（`build_latest_json`、約 130KB） | generate_status | 10 分 |
| `/about/` `/app/` | 2 | サイト説明・デスクトップ版の案内。`/app/` と `/app/forecast/` は上にボタンと画面の例（`wwwroot/Images/App/`、解析と観測だけ）、入れ方は OS ごとの状況つき。上のボタンの先頭は Windows 版のダウンロード（`weatherlib/app_release.py` が GitHub の Releases から、いちばん新しい `AIseed-Weather-windows-*.zip` を引く。1 時間 `~/.cache/weather-site/app_release.json` に置き、引けなければ古い結果、それも無ければリリース一覧へのリンク）。指で触る端末には「パソコンで使うアプリ」の案内とページを送るボタン（2026-10-15 の /app/ は人のアクセスの 55% がスマートフォン・タブレット）。`assets/js/app-pages.js` が、外へのリンク（kaiseki の出来事 `out`）・コマンドを写した・ページを送った（`use`）を記録する | generate | 毎時 |
| `/privacy/` | 1 | 免責事項・プライバシーポリシー（旧サイトは www.time-j.net の共通ページ。このサイトで実際に使っている物だけを書く） | generate（`build_privacy`） | 毎時 |
| `/kaiseki/` `/kaiseki.js` | 1 | 自前のアクセス解析（aiai-pro の kaiseki）の知らせ（外部送信規律）とスクリプト。`WEATHER_KAISEKI_TO` があるときだけ作り、全ページの `</head>` の前にスクリプトを入れる。無ければ消す（weatherlib/kaiseki.py） | generate（`build_kaiseki`） | 毎時 |
| `/app/develop/` | 1 | **アプリの開発マニュアル**（環境構築・構成・スキル・設計原則） | generate | 毎時 |
| `/app/forecast/` | 1 | **数値予報の天気図をアプリで描く使い方**（描ける図・旧サイトの GFS の図との対応・入れ方・取得元の選び方・画面の操作）。画面の例は解析（T+0）だけを写す（`wwwroot/Images/App/`） | generate（`build_app`） | 毎時 |
| `/forecast/` | 1（設定したときだけ） | **数値予報の地図**（ECMWF IFS 0.25° の日本周辺と北極の 10 製品、10 日先まで）。`{WEATHER_CHARTS_BASE}/latest.json` を読んで図を出すだけ。図は R2。[forecast-charts.md](forecast-charts.md) の「サイトの地図」 | generate（`build_forecast`）／図は `tools/publish_site_charts.py` | 図は 1 日 2 回 |
| `/gfs-guide/` | 1 | **GFS の天気図を探す人の案内**（GFS とは・掲載終了・予報図を見られる外部サイト（NOAA MAG・Windy・NCEP の資料）・アプリは ECMWF で GFS は描かないこと）。旧サイトの `/Gfs/…` の行き先。予報図は載せない。`/gfs/` に置かないのは転送の `/gfs/*` が自分にも当たるから | generate（`build_gfs_guide`） | 毎時 |
| `/data/` | 1 ＋ `.md`・`llms.txt`・`catalog.json` | **データの入口**。データセットの一覧・早見・決まり・約束。下の「データの入口」 | generate（`build_data_portal`） | 10 分（中身が同じ説明は書き換えない） |
| `/data/normals/` | 1 ＋ 配布ファイル | 平年値 1991–2020（月・年・日）と、時刻別の気温の平年（**当サイトの推定**） | generate（`build_data_normals`、書き出しは export_normals） | 元の平年値が変わったとき |
| `/data/stations.json`・`.xlsx`・`/data/station/{番号}.json` | 一覧 2 ＋ 地点ごと 約 1,342 | 番号の対応と、1 地点を 1 回で読める JSON | generate（`build_data_stations`、書き出しは export_stations） | 日別値・観測所の情報が変わったとき |
| `/data/daily/` | 1 ＋ 配布ファイル | **日別の観測データ**（気温・降水・日照、1880 年〜、廃止地点を含む。月ごと・年ごと・地点ごとの NetCDF、年ごとの Parquet、月ごと・地点ごとの Excel） | generate（書き出しは export_dist → export_tables → export_months → export_excel） | ストアの更新時 |
| `/data/download/` | 1 ＋ `stations.json` | **気象データのダウンロード**。配っているファイル（月ごと・半月ごと・地点ごと・平年値・観測所）をそのまま並べる。R2 の時別の値は、全国の月ごとの NetCDF（年代ごとに畳む）と、選んだ地点の全期間の Excel・NetCDF（下の「データの入口」の `files.json`）。リンクは HTML に書き、スクリプトは Excel/NetCDF の切り替えと地点を探すところだけ（`weatherlib/download_page.py`・`assets/js/download-page.js`）。`#station={番号}` でその地点が開く。前にこの URL にあった道具の引数（`?station=` など）が付いていれば `/data/custom/` へ送る | generate（`build_data_download`） | 毎時 |
| `/data/custom/` | 1 | **条件を指定して作る**。地点・期間・項目を選んで Excel を保存する（書き出しは `assets/js/xlsx-write.js`）。気象庁の「過去の気象データ・ダウンロード」の代わり。すべてブラウザの中（`assets/js/data-download.js`）で、読むのは `/data/daily/stations/{code}.csv.gz` だけ。選んだ内容は URL に入る。環境変数 `WEATHER_HOURLY_BASE` に時別の値の置き場（`index.json` と `{code}/{年}.csv.gz`）を入れると「1時間ごと」が出る | generate（`build_data_download`） | 毎時 |
| `/data/amedas/` | 1 ＋ 配布ファイル | **アメダス 10 分値アーカイブ**（半月ごとの NetCDF・索引・地点一覧） | generate | 10 分 |

### 過去の記録のページ（枠 ＋ 月ごとのデータ）

旧サイトの日ごと・月ごとのページは日付の数だけあり、1 枚ずつ作ると Pages の
上限（2 万ファイル）を超える。そこで種類ごとに枠を 1 枚（`/history/day/`・
`/history/month/`・`/history/monthly/`）作り、旧 URL は `_redirects` の **200**
（URL はそのままで行き先の中身を返す）で枠につなぐ。枠のスクリプト
（`assets/js/history.js`）が URL を読み、月ごとのデータを取ってきて表を描く。

- データは `public/data/history/`（`weatherlib/history.py` の `export`）。集計はここで
  済ませ、スクリプトは順位を付けて並べるだけ。形はモジュールの先頭に書いてある
  - `{年}/{月}.json` その月の日ごと・種類ごとの地点（大きい月で約 660KB、圧縮して約 180KB）
  - `{年}/monthly.json` 月の平均気温のランキング
  - `table/{種類}{月}.json` 月の日ごとの地点数
  - `stations.json` 地点番号 → 名前・府県・地点ページの URL 名
- 変わった年（とその翌年。連続日数が年をまたぐ）と今年だけ書き直す。年のファイルの
  大きさと更新時刻を `data/history_state.json` に控える。全部で 147 年・約 1,950 本・
  58MB、全部書き直しても deb2 で十数秒
- 過去の年の夏・冬のページは年ごとのファイル（`build_past_seasons`。今季と同じ
  `build_season_pages`）。年のデータか作り方が変わった年だけ作り直す
  （`data/past_seasons.json`）。観測した地点が無い年は作らない
- 資料不足値（品質 4 以下）は気象庁と同じ扱い: その日の一覧には「]」を付けて載せ、
  月平均・期間の極値・日数には使わない。日ごとのページに南鳥島と富士山は入れない

**10 分ごとに作り直すのは status 配下の 1,293 ページ**（43MB）。
残りは毎時。`generate.py` はサイト全体を、`generate_status.py` は Status
だけを受け持つ。分けているのは、10 分ごとに 3,132 ページを作り直すのが
無駄だから。

## データの入口（/data/・llms.txt・catalog.json）

設計は [plans/data-first.md](plans/data-first.md)。主役はファイルで、ページは見本と中身の確かめ場所。

**説明は 1 か所にしか書かない。** `weatherlib/datasets.py`（日別の列だけは `export_tables.py` の `COLUMNS`）が
定義で、`weatherlib/portal.py` が `/data/`・`/data/normals/`・各 `.md`・`/llms.txt`・`/data/catalog.json`・
schema.org の JSON-LD を作る。`/data/daily/` の例と `amedas-latest.json` の列の順番も同じ定義から。
**期間・地点数・大きさ・最終更新は定義に書かず**、生成のときに `public/data/` の実物から数える。
雨だけの地点や日照は始まりが大きく違うので、項目ごとに数える。全地点の CSV がそろうまでは、項目ごとの数を出さない。
ファイルが無いデータセットは一覧に出さず、どこからもリンクしない（地点のページ・雨温図の「この地点のデータ」も同じ）。

- **URL の元は 2 つ。** ページは `WEATHER_SITE_ORIGIN`、データファイルは `WEATHER_DATA_BASE`
  （既定 `https://weather.time-j.net/data`）。weather.time-j.net は Pages の独自ドメインで、pages.dev 側の
  ブラウザの検査を切れないため、Python の標準の User-Agent には 403 を返し続ける。データファイルを R2
  （`https://data.time-j.net/`）から配るようにしたら、`WEATHER_DATA_BASE` を変えるだけでよい（相対パスは同じ）。
  R2 へ上げる仕組みはまだ無い
- **書き出し**（どちらも別のプロセス。失敗しても公開は止めない）
  - `export_normals.py` → `dist/normals/`。`master/normals*/` の大きさ・更新時刻が変わったときだけ。
    polars が無ければ Parquet を作らない（NetCDF は作る）
  - `export_stations.py` → `dist/stations/`。地点の CSV（sha256）・情報・平年値が変わった地点だけ。1 回 40 秒まで、
    残りは次の回。1,342 地点を全部作るのは約 1 分（開発機の見積もり）。毎日の蓄積の後は観測中の地点が全部変わる
  - `export_months.py` → `dist/daily/months/`（全地点 × 1 か月の NetCDF と `index.json`）。元の年の .nc が変わった
    年だけ。変わらない月は置き換えない
  - `export_excel.py` → 月ごと・地点ごと・平年値・観測所の `.xlsx`。**officework 0.23.0 以上**が無いサーバーでは
    作らず、ページにもその列を出さない。地点ごとの本は前の月の終わりまで。初回は冊数が多いので何回にも分かれる
- **配る CSV は持たない**（2026-12-28 にやめた。人が開く物は Excel、プログラムと AI 向けは NetCDF）。
  残っている `daily/stations/{code}.csv.gz` は `/data/custom/` の道具が中で読む物で、案内に出さない。
  1 時間ごとの値（R2）も NetCDF と Excel を案内する。R2 の CSV は残すが、案内しない（`/data/custom/` の道具が中で読む）
- **時別の NetCDF と Excel（R2）**は、手元のファイルではなく `{WEATHER_HOURLY_BASE}/files.json` を 6 時間ごとに読んで
  出す（`portal.hourly_files`。控えは `dist/hourly_files.json`、読めなければ前の控え）。項目・年・地点・大きさは
  そこから数えるので、R2 に足して上げれば頁に出る。
  - `files.json` が一度も読めないうちは、前のままの CSV の案内（`datasets.HOURLY_CSV`。くわしいページは `/data/custom/`）
  - `/data/download/` の地点の欄は、`files.json` に無い地点だけ年ごとの CSV のボタンになる（`index.json` をブラウザが読む）
  - `WEATHER_HOURLY_BASE=`（空）なら、時別の値はどこにも出さない（`/data/custom/` の「1時間ごと」も出ない）
- **記録**（`station/{番号}.json` の `records`）は配布の CSV から当サイトが計算する。品質 4 以下は除き、
  使った期間を添える。気象庁の「観測史上」ではないと明記する
- 平年値の 2 月 29 日は、元に値があるときだけ行を作る
- `_headers` は `/data/*` に CORS、拡張子ごとに Content-Type。**Pages は当てはまる規則を全部重ねて、同じ
  ヘッダをカンマでつなぐ**ので、1 つのファイルに同じヘッダが 2 回付かないように書く（`generate.py` の `HEADERS`）
- 列や URL を変えるときは、`datasets.py` の `SCHEMA_VERSION` と `CHANGES` を足す
- 利用の数は、ファイルのリンクと保存ボタンの押下（`data-ev`、kaiseki の出来事 `data`）だけ。ファイルの取得は数えない
- テストは `tests/site/test_data_portal.py`（時別の変数の表と例は、`export_hourly_files.py` で作った小さな物で確かめる）

## データの配布（/data/amedas/）

気象庁のアメダス 10 分値は気象庁のサイトで約 9 日しか公開されない。
`fetch_amedas_mirror.py` が半月ごとに封入した NetCDF-4（`public_amedas/archive/`）を、
`generate.py` の `build_data_amedas` が説明ページ・機械向けの索引（`index.json`）・
地点一覧（`station/index.json`）と一緒に配る。

- ファイルの一覧と変数の表は、生成のたびに実物の NetCDF から作る
- 欠けた半月（収集が止まっていた期間）も一覧に出す。半月の最終日が取得窓（10 日）
  から外れるまでは「まとめる前（○日ごろ公開）」と出す（ミラーがそのときに封入する）
- 生の 10 分値 JSON（`map/`）は配らない。気象庁が配っている期間と重なるため
- 1 時間値（`hourly/{YYYY}/{MM}-{1|2}.nc`）は、10 分値の半月ファイルから毎正時の時刻だけを
  抜いたもの（`fetch_amedas_mirror.py` の `ensure_hourly`。封入の後に作る）。約 1/6 の大きさ
- 地点別データにしか無い要素（最大瞬間風速・日最高最低の起時）は、日別の値を
  月ごとの NetCDF（`daily/{YYYY}/{MM}.nc`）で配る（`weatherlib/pointdaily.py`）
- 1 ファイルは半月で約 15MB（Pages の上限 25MiB の内）。同じ大きさ・時刻のものは
  写し直さないので、10 分ごとの生成でも重くならない
- 利用条件は気象庁ホームページのコンテンツと同じ「公共データ利用規約（第1.0版）」。
  出典と、編集・加工したデータであることの記載を求める（NetCDF の属性にも入っている）
- `_headers`（サイト直下）で NetCDF の Content-Type と CORS を設定する

## 日別の観測データ（/data/daily/）

一番よく使われるデータ。`export_dist.py` が観測ストアの日別値（最高・最低・平均気温、
降水量、日照と品質・起時）を `dist/daily/` に、年ごと（全地点 × 1 年）と地点ごと
（1 地点 × 全期間）の NetCDF として書き出し、`generate.py` の `build_data_daily` が配る。

- 書き出しはストアが書き換わったとき（毎日の蓄積・月次の確定値置換の後）だけ走る。
  10 分ごとの生成では写すだけ（書き出しは 30 秒ほど）
- 生成時刻をファイルに入れず、中身が同じなら置き換えないので、Pages へ上がるのは
  変わった年・地点だけ
- 廃止地点（旧 WeatherCore のダンプにある阿蘇山・伊吹山など 56 地点）も含める
- 全期間・全地点を 1 本にしたものは Pages の 25MiB を超えるので作らない
  （年ごとは最大 1.5MB、地点ごとは最大 0.6MB）

### 表のファイル（Parquet・CSV）

pandas・DuckDB・表計算ソフトの人は NetCDF をそのまま使いにくいので、`export_tables.py` が
NetCDF から年ごとの Parquet（全地点 × 1 年、最大約 2MB）、地点ごとの `.csv.gz`
（最大約 0.5MB。`/data/custom/` の道具が中で読む。案内には出さない）を作る。列の定義は `export_tables.py` の `COLUMNS` だけに
書き、頁の列の表もそこから作る。ファイルの一覧は `manifest.json` の `tables`
（path・bytes・sha256。今までの鍵は変えていない）。

- 増えるのは約 1,490 ファイル・約 310MB（Pages の上限は 20,000 ファイル・1 本 25MiB）
- `generate.py` が別のプロセスで呼ぶ。失敗しても polars が無くても、NetCDF と頁は出る
- 1 回の生成で使うのは 40 秒まで（固まれば 90 秒で打ち切る）。残りは次の回に作る。
  全部作ると開発機で約 55 秒なので、初回は 2 回（遅い機械ではそれ以上）。控えは
  `dist/daily/.tables.json`
- 呼ぶのは `manifest.json` の更新時刻が変わったときと、作り残しがあるときだけ。10 分ごとの
  生成で 1,500 本を読むことはない
- 毎日の蓄積の後は、観測中の地点の CSV が全部変わる（1 日 1 回、約 1,300 本を上げ直す）

**配信の振る舞い（2026-12-28 に公開サイトで確かめた）。** 頁の例を変えるときは踏まえる。

- Cloudflare は Python の `urllib` の標準の User-Agent を 403（error 1010）で断る。
  pandas の例には `storage_options={"User-Agent": ...}` を付けている
- Pages は Range を無視して全体を返し、HEAD に Content-Length が無い。DuckDB と
  pandas は全体を取って読めるが、polars の `read_parquet(URL)` は失敗する。
  「必要な部分だけ読める」とは書かない

## 旧サイトの URL との互換（weather.time-j.net）

公開先は `weather.time-j.net`。**いまは旧システム（WeatherCore）が動いていて、
新しいサイトはいずれ同じドメインでそれを置き換える。** 旧 URL で張られたリンクや
検索結果を切らないよう、旧 URL はすべて新しいサイトのどこかに着くようにする。
`check_legacy_urls.py` が、旧サイトをリンクでたどって集めた 4,154 件
（`legacy/old_paths.json`）を生成済みの `public/` でたどって確かめる（2026-10-06、
実データで 4,154 件すべて着く。Pages のプレビューでも同じ）。

### URL は小文字（正規化）

旧サイト（ASP.NET）は大文字小文字を区別しなかったので、リンクの表記が揺れている
（`/Stations/JP/Tokyo`・`/stations/jp/tokyo`）。Pages は区別し、`_redirects` の一致も
区別する。そこで **サイトの URL はすべて小文字にし、大文字を含む要求は小文字へ送る。**

- 生成側は、書き出すパスとページ内のサイト内リンク（`href`・`src`・`action`）を
  `weatherlib/siteurl.py` で小文字にする。テンプレートやコードには旧サイトと同じ表記
  （`/Summer/Ranking`）が残っていてよい。データファイルの名前も小文字
- 生成の最後に、`public/` から大文字を含むパスを消す（`sweep_uppercase`）。小文字に
  する前のページを残すと、同じページが 2 つの URL で公開されるため
- 大文字から小文字への転送は **Cloudflare の転送ルール**（time-j.net のゾーン。下）。
  ルールの無い環境（`*.pages.dev` など）では `404.html` のスクリプトが小文字へ送る
  （404 のあとの転送なので、検索エンジン向けには転送ルールが要る）

転送ルール（Rules → Overview →「Create rule」→「Redirect Rule」。2026-10-06 に設定済み。設定は運用者が行う。
無料プランでは正規表現の `matches` が使えないので、大文字は `contains` を並べて見る）:

```
名前:   URL を小文字へ
条件（式を編集）:
  (http.host eq "weather.time-j.net" and (
    http.request.uri.path contains "A" or http.request.uri.path contains "B" or
    … 同じ形で "C" から "Y" まで …
    http.request.uri.path contains "Z"))
転送先: Dynamic   式: concat("https://weather.time-j.net", lower(http.request.uri.path))
状態:   301    クエリ文字列を保持: オン
```

### 転送（_redirects）

小文字にした後の URL について、同じページが無いものを `_redirects` で送る
（`generate.py` の `legacy_redirects`）。表は旧サイトの表記で書き、最後に小文字に
そろえる。行き先が自分自身になった行（旧サイトの別名 `abashiri` など）は除く。

- **地点ページ・雨温図は旧サイトの URL 名の小文字**（`/stations/jp/abashiri`）で作る。
  対応は `legacy_slugs.py` が旧サイトの一覧（府県番号 ＋ 日本語名）から取り、
  `WeatherStatic/legacy/station_slugs.json` に残した（910 地点）。旧サイトが自分の
  リンクで使っていた別名（`/Climate/Chart/akita`、`Tokyoold` など 61 件）もそこにある。
  **旧システムを止めたら取れないので、この JSON と `old_paths.json` は消さない**
- 301 … 同じ中身のページが別の URL にある（入口・平年値の月・廃止地点）。旧サイトの GFS の
  予報図（`/gfs`・`/gfs/*`）は、予報図を載せない代わりに `/gfs-guide/`（見られる所とアプリの案内）へ
- 302 … 今年・今季の年のページ（`/summer/ranking/2026` → `/summer/ranking/`）
- 200 … 日ごと・月ごとの過去のページ（上の「過去の記録のページ」）と、地点ごとの月の最高・最低気温
  （`/stations/jp/:name/{1〜12}` → `/stations/jp/:name/month/`）。月ごとに 1 行で 12 行。`*` にしないのは、
  地点ページ `/stations/jp/{地点}/` にも当たるから。地点ページの無い地点（旧サイトの別名・廃止地点）や
  1〜12 でない月は 404 になり、`404.html` のスクリプトが地点の URL へ送る（そこから上の 301 が今の行き先へ）
- Pages の `_redirects` は**実ファイルより先に効く**。ファイルのある URL に当たる行を
  置かないこと（過去の年の夏・冬のページなど）
- Pages の `_redirects` の決まり: 固定の転送をパターン付きより前に置く。名前付きの
  置き場所（`:year`）は転送先で使わないと無効になり（2026-10-05）、クエリには差し込まれない。
  転送先のパスで使う置き場所だけを許し（月の最高・最低気温の `:name`）、ほかは `*` を使う。200 の行き先は拡張子なし（`/history/day/`。`day.html` と書くと
  Pages が拡張子を外す 308 を挟む）。上限は固定 2,000 件・パターン付き 100 件。
  生成時に並び順・小文字・自己当たり・上限を確かめる
- URL 名を変えたときに残る古いページは、生成のたびに片付ける（地点ページ・雨温図・
  実況の地点ページ・雨温図の比較用データ）
- テンプレートで固定の地点へリンクするときは `slug_by_intl(国際地点番号)` を使う。
  URL 名を直書きしない
- `sitemap.xml` の URL は `https://weather.time-j.net`（`WEATHER_SITE_ORIGIN` で変えられる）

## テンプレート

Jinja2。`templates/_layout.html` が全ページの外枠。

```
_layout.html          外枠（ヘッダ・フッタ・テーマ切替）
partials/_navbar.html グローバルナビ（9 項目。nav_active で現在地。「データ」は入口があるときだけ）
partials/_region_filter.html  地方別の絞り込みチップ
temperature/_submenu.html     気温ページのサブメニュー
status/_submenu.html          実況ページのサブメニュー
```

ナビは配列をループして出す。9 項目それぞれに条件式を手で書き写す形だと、
片方だけ足し忘れる（`class="active"` は付くのに `aria-current` が無い、など）。

### お知らせの枠（勉強会など）

`generate.py` の `EVENTS`（題・日時・場所・一文・URL・`hide_after`）のうち、`hide_after` を過ぎていない
ものを、`templates/partials/_events.html` の小さな枠で、トップ・`/app/`・`/app/forecast/`・`/gfs-guide/` の上に出す
（`weatherlib/events.py` の `active_events`。生成は毎時なので、過ぎれば次の生成で消える。タイムゾーンの無い
`hide_after` は日本時間）。新しい催しは `EVENTS` に 1 件足すだけ。トップだけ、枠の最後にアプリの紹介の 1 行が付く。

### 共有したときの絵と説明（OGP）

`_layout.html` の `<head>` が、`<meta name="description">`・`og:*`・`twitter:card` を出す
（Facebook などで URL を共有したときの絵と説明）。

- 絵は `wwwroot/Images/Og/` の 1200×630 の JPEG が 2 枚。`site.jpg`（既定。左に文字、右に東京の
  雨温図）と `app.jpg`（`/app/` 系 3 枚と `/gfs-guide/`。アプリの地図の画面と文字）。`og:image` の URL は小文字
  （`https://weather.time-j.net/images/og/site.jpg`。公開の URL はすべて小文字）
- 絵は `make_og_images.py`（一度だけ使う道具）が作る。作り直しは `../.venv/bin/python make_og_images.py`。
  JPEG もコミットし、generate のたびには作らない。東京の雨温図は気象庁の平年値（1991–2020）
- 説明文の既定は `_layout.html` の `default_description`。ページ側は `{% extends %}` の下に
  `{% set og_image = "app" %}`・`{% set description = "…" %}` を書いて上書きする（`/app/` 系 3 枚が使っている）
- `og:url` と `<link rel="canonical">` は、同じ値（`https://weather.time-j.net/` ＋ 公開のパス。
  `index.html` は落として `/` で終える）。`_layout.html` には目印 `__PAGE_URL__` だけを書き、
  `generate.py` の `write()` が書き出すパスから作った URL に置き換える（`weatherlib/siteurl.py` の
  `with_page_url`）。目印が残ったままなら `write()` の assert で止まる。`404.html` は正規の URL を
  持たないので、2 行とも出さない。`fb:app_id` は入れない（Facebook のアプリが要るため）
- 出ないページ: `404.html` と `status/` の下（レイアウトを使わない別の生成物）
- 公開の後、Facebook の「シェアデバッガー」（https://developers.facebook.com/tools/debug/）で
  URL を読み直させる。前に共有を試した URL は古い表示が残る

## CSS

Bootstrap 3 と jQuery は使わない。2 枚だけ。

| | 役割 |
|---|---|
| `assets/site-base.css` | 土台。Bootstrap から借りていたクラス（`.container` `.row` `.col-xs-*` `.btn` `.navbar` 等）を自前で実装 |
| `assets/site.css` | 配色とコンポーネント。CSS 変数で light/dark を切り替える |

読み込み順は base → site。base が「Bootstrap が提供していた土台」、site が
見た目。この分担なので、既存テンプレートを書き換えずに Bootstrap を外せた。

### ヘッダは幅で 3 段階

メニュー 9 項目が約 750px を要するので（左右の余白は 5px）、1 行に収まるのは container が
最大幅（1180px）のときだけ。

| 幅 | 形 |
|---|---|
| 1181px〜 | 1 行（ロゴ｜メニュー｜検索｜テーマ切替） |
| 961〜1180px | 2 段（1 段目にロゴと切替、2 段目にメニューと検索） |
| 〜960px | ハンバーガー |

中間幅で項目ごとに折り返すと「アプリだけ 3 行目」という崩れ方をするので、
2 段目は `flex-basis: 100%` で行ごと確保する。

開閉は checkbox ＋ CSS で行う（JS 不要）。ただし checkbox を
`display: none` にするとキーボードで到達できなくなるため、
「見えないがフォーカスは受ける」形にしてある。961px 以上では
ハンバーガー自体が無いので `display: none` に戻し、何も起きないタブ止まりを
作らない。

## ブラウザ側で動くもの

静的サイトだが、いくつかはブラウザで動く。

| | 何を |
|---|---|
| テーマ切替 | `<html data-theme>` を localStorage に保存。描画前に同期実行してちらつきを防ぐ |
| 地方別の絞り込み | 表の行を JS で出し入れ（`_region_filter.html`） |
| 雨温図の比較 | `assets/js/climate-compare.js` ＋ d3 |
| Python グラフ工房 | Pyodide でブラウザ内 Python。`weatherlib/svgchart.py` をページに同梱 |

`/status/lab/` は `/data/amedas-today-{要素（小文字）}.json` を fetch する。
要素ごとにファイルを分けてあるのは、まとめると数 MB になり初回表示が
重いから（1 ファイル gzip 後およそ 60KB）。

```
public/data/amedas-today-temp.json          気温
public/data/amedas-today-humidity.json      湿度
public/data/amedas-today-pressure.json      現地気圧
public/data/amedas-today-normalPressure.json 海面気圧
public/data/amedas-today-wind.json          風速
public/data/amedas-today-precipitation10m.json 10 分降水量
public/data/amedas-today-precipitation1h.json  1 時間降水量
public/data/amedas-today-sun10m.json        10 分日照
public/data/current.json                    主要都市の現在値
```

## グラフは SVG を自前で作る

`weatherlib/svgchart.py`。matplotlib も JS のグラフ部品も使わない。

- `uonzu_svg` … 雨温図。`narrow=True` はスマートフォンの幅用（360×440。広い図を縮めると文字が約 5px になるため。ページは両方を持ち、600px 以下で切り替える。表も月を行にした形に替える）
- `intraday_svg` … 当日の 10 分値推移（時刻軸）
- `trend_svg` … 複数日の推移
- 目盛りの刻みは `_nice_step`（log10 で桁を出す）

文字列で SVG を組み立てるだけなので依存が無く、Pyodide でもそのまま動く。
同じコードをサーバー側の生成とブラウザ内 Python の両方で使える。

## 検索

ヘッダに Google カスタム検索の窓がある。**外部への唯一の依存**。
外すなら代わりが要る（3,132 ページのサイトを検索なしにはできない）。
`public/` を走査して `<title>` から索引 JSON を作り、ブラウザ内で絞り込む
案がある。1,286 地点の名前が引けるので Google CSE より使い勝手は良くなる
見込み。未着手。

## これから考えること

**実況ページ 1,293 枚を 10 分ごとに作り直している**（43MB を毎回 Cloudflare
へ送る）。地点ページ 1,287 枚は同じ器に別の地点を流し込んでいるだけなので、
1 枚の器が R2 を直接読む形にすれば、この山は消える。

地点ページ 1,287 枚は検索の入口にもなるが、サイトが自分専用なら
その論拠は弱い。R2 直読みを選びやすくなった。

- 実況の表・地点ページ … R2 直読み（10 分ごとの更新が要る部分）。
  アプリと同じデータを同じ URL で読むので、実装の検証も兼ねる
- 統計・ランキング・雨温図 … サーバー側で生成（日次で足りる）
