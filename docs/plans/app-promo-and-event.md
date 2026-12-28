# /app/ の Windows 版ダウンロードと、勉強会のお知らせ（設計）

2026-10-22。設計: Opus（Weather アプリ開発）、実装: Sonnet（Weather アプリ実装）。

## 経緯

- 利用者の依頼: 「アプリの宣伝と一緒に、イベントの宣伝もできればして https://connpass.com/event/410690/」。
- 勉強会（connpass のページより）:
  - 題: 「PHP緊急脆弱性対応：静的サイト+Fletフォームへの作り直し勉強会」
  - 日時: 2026/10/25（日）20:00〜
  - 場所: オンライン（Google Meet）
  - 参加費: 無料
  - 中身: PHP・WordPress を使わない形（静的な HTML のサイトと、`flet build web` で作る Flet の問い合わせフォーム）に作り直す。
- /app/ に来る人の 42% が Windows。それなのに、入れ方の表の Windows は、まだ「まだ確かめていません」のまま。
  - Windows 版は GitHub Release に試験版がある（app-v0.1.1、zip、2026-10-18）。
  - 利用者は 0.1.0 を win11 で動かして「動作はします」と確かめている。

実装の前に `docs/web.md` と、`templates/app/index.html`・`templates/home.html` を読む。

---

## I-1. /app/ の Windows 版ダウンロード

### いちばん新しい Windows 版を、生成のたびに GitHub から引く

版を上げるたびに手で書き換えずに済むようにする（利用者の「もっと簡単に」の方針）。

`weatherlib/app_release.py`（新規）:

```python
def latest_windows_release() -> dict | None:
    """{"version": "0.1.1", "zip_url": "...", "page_url": "...", "size_mb": 209, "published": "2026-10-18"} か None。"""
```

- GitHub API `https://api.github.com/repos/aiseed-dev/weather/releases?per_page=10` を引く。
  - タグが `app-v` で始まり、名前が `AIseed-Weather-windows-*.zip` の資産を持つものの中で、いちばん新しいものを選ぶ。
  - 試験版（prerelease）も含める。今は全部が試験版のため。
- 取得した結果を、`~/.cache/weather-site/app_release.json` に 1 時間置く。
  - 生成は毎時と 10 分ごとに走るので、API を叩きすぎないようにする。
  - 認証なしの上限は 1 時間 60 回。
- 取得に失敗したときは、置いてある古い結果を使う。それも無ければ None を返す。例外は外に出さない。
- User-Agent は `weather.time-j.net site generator` と名乗る。

### /app/ の表示

- 上のボタンの並び（`app-cta`）の先頭に、Windows のボタンを置く。
  - 文: 「Windows 版をダウンロード（試験版 0.1.1・zip 209MB）」。版と大きさは、上の関数の値を入れる。
  - リンク先は zip。
- 入れ方の表の Windows の行を、次のように替える。
  - 「試験版があります。zip を展開して `AIseed Weather.exe` を開きます（下の手順）」
- 入れ方の節に、Windows の手順を足す。短く、番号付きで書く。
  1. zip をダウンロードして、右クリックの「すべて展開」で展開する。
  2. 展開したフォルダーの `AIseed Weather.exe` を開く。
  3. 初めて開くと「Windows によって PC が保護されました」と出ることがある。
     - 署名の無いアプリのため。
     - 「詳細情報」→「実行」で開く。
  4. 最初の画面の「設定ファイルを開く」で、使うデータの取得元を選び、保存してから開き直す。
  - 最後に「リリースの一覧（GitHub）」へのリンク（`page_url`）を置く。
- `latest_windows_release()` が None のとき（GitHub に届かない、資産が無い）:
  - ボタンは「Windows 版（GitHub のリリース）」として、`https://github.com/aiseed-dev/weather/releases` へつなぐ。
  - 表と手順は、上と同じ文にする。
- 外へのリンクのクリックは、`app-pages.js` が `out` として記録する。足す処理は無い。
- /app/forecast/ にも、同じボタンを、今の「入れ方を見る」の近くに置く。

## I-2. 勉強会のお知らせ（日が過ぎたら自動で消える）

### データ

`generate.py` に定数を置く。

```python
EVENTS = [
    {
        "title": "PHP緊急脆弱性対応：静的サイト+Fletフォームへの作り直し勉強会",
        "when": "2026年10月25日（日）20:00〜",
        "where": "オンライン（Google Meet）・無料",
        "summary": "PHP・WordPress のサイトを、静的な HTML のサイトと Flet の問い合わせフォームに作り直します。",
        "url": "https://connpass.com/event/410690/",
        "hide_after": "2026-10-26T00:00:00+09:00",
    },
]
```

- 生成のときに、`hide_after` を過ぎていないものだけを渡す。
  - 生成は毎時走るので、過ぎれば次の生成で消える。
  - 日時の比較は、タイムゾーン付きで行う。
- 新しい勉強会は、この表に 1 件足すだけで出る。

### 表示

`templates/partials/_events.html`（新規）:

- 渡された催しが 1 件以上あるときだけ、小さな枠を出す。
  - 見出しは「お知らせ：勉強会」。
  - 中身は、題（connpass へのリンク）、日時・場所、一文。
- 色は、サイトの淡い強調色（`--accent-light` など）にする。目立たせすぎない。
- 置く場所:
  - トップ（`home.html`）: 本文のいちばん上。
  - /app/ と /app/forecast/: 上のボタンの帯（`app-hero`）のすぐ下。
- ほかのページには出さない。

---

## 確かめ方

1. 試験:
   - `weatherlib/app_release.py` の試験を作る。
     - API の応答を偽物にする。本物の GitHub は叩かない。
     - 調べること:
       - 新しいものを選ぶ。
       - Windows の zip が無いリリースは飛ばす。
       - キャッシュを使う。
       - 失敗したら古いキャッシュを使い、それも無ければ None を返す。
   - EVENTS の絞り込みは、`hide_after` の前と後の 2 通りを試す。
2. dev で生成し、次を目で見る。
   - トップ、/app/、/app/forecast/ にお知らせが出る。
   - /app/ に Windows のボタンと手順が出る。
   - スマートフォンの幅（375px）で、はみ出さない。
   - dev から GitHub API を 1 回引いてよい。公開の情報を読むだけなので。
3. `hide_after` を過去にした場合に、お知らせが消えることを確かめる。手元で一時的に書き換えて試す。
4. コミットと push は、利用者がそのセッションで指示したときだけ。公開は Opus が、利用者の指示で行う。
   - 勉強会は 10/25 なので、早めに知らせる。

---

## I-3. アプリの宣伝（同じ公開で出す）

利用者の指示: 「アプリの宣伝も一緒にやって」。勉強会のお知らせと同じ公開で、次の 3 つを出す。

### (a) /app/forecast/ を、検索で来る人の言葉に合わせる

Search Console（3 か月）の上位の検索語:
- 「gfs 気象」2,976 クリック
- 「アメリカ海洋大気庁 天気図」1,210
- 「noaa 天気図」1,209
- 「アメリカ海洋大気庁」875
- 「noaa 天気予報」375
- 「10日間 天気図 アメリカ」241

どれも旧 GFS の予報図を探していた人で、今は全員が /app/forecast/ に着く。
そこで、ページの題と説明と冒頭に、その人たちの言葉を入れる。
**アプリは GFS を描かない**ので、「GFS が見られる」とは書かない。「後継」「代わりに」と正直に書く。

- `build_app` の page_title:
  「10日先までの天気図を自分で描く — 旧 GFS（NOAA）予報図の後継｜AIseed Weather」
- `description`:
  「旧 GFS（アメリカ海洋大気庁 NOAA）の予報図ページの後継。ヨーロッパ中期予報センター（ECMWF）の
  10日先までの数値予報の天気図（地上の気圧配置・500hPa 高度・850hPa 気温・降水量）を、
  無料のアプリ AIseed Weather で自分のパソコンに描けます。Windows 版あり。」
  - Windows 版の一言は、I-1 の関数が None でないときだけ入れる。
- 冒頭（`app-hero`）の 2 段落目を、次の趣旨に直す。
  「以前ここにあった GFS（アメリカ海洋大気庁 NOAA の数値予報）の予報図は、気象業務法のため終了しました。
  代わりに、ヨーロッパ中期予報センター（ECMWF）の数値予報で、同じ種類の図を10日先まで、
  デスクトップアプリ AIseed Weather で自分のパソコンに描けます。」
  - 「10日先まで」は、アプリの予報の範囲（ECMWF Open Data の HRES。`products/catalog.py` などで確かめる）に合わせる。
    合わなければ数字を直す。
- h2 は今のまま（「数値予報の天気図は、デスクトップアプリで」）。

### (b) 旧 URL /forecast/ の 404 を直す

`/Forecast` は 301 で /app/forecast/ へ送れている。ところが `/forecast/`（末尾に /）は、
本番で 404 になる（2026-10-17 に確認）。
`legacy_redirects` に `/Forecast/* /App/Forecast/ 301` を足す。
`/Gfs/*` と同じ形にし、プレースホルダーの決まり（`:name` は行き先で使う）にも合わせる。
`check_legacy_urls.py` と `_redirects` の検査が通ることを確かめる。

### (c) 勉強会のお知らせから、アプリへつなぐ

`_events.html` の枠の最後に、小さく 1 行を足す。
「このサイトのアプリ AIseed Weather も Flet で作っています → アプリの紹介」（/app/ へのリンク）
- /app/ と /app/forecast/ では、自分のページへのリンクになるので、この行は出さない（トップだけ）。
- 勉強会で AIseed Weather を見せるかどうかは分からない。なので「勉強会で紹介」とは書かない。

---

## I-4. GFS を探す人のためのページ（/gfs-guide/）（2026-10-22 追加）

### 経緯

- 利用者より: 「gfsのページのアクセスが大幅に減少しているので」。
- 案の 1（GFS を探す人のための本物のページを置く）に決まった（「1で進めて」）。
- 旧 /Gfs/… は、今はすべて /app/forecast/（アプリの使い方）へ 301 で送っている。
  - 転送先が探し物（GFS の予報図）の答えになっていないので、Google が旧 URL を外しつつある。
  - 検索から来る人は、10-08 の 782 人から 10-17 の 249 人に減った。
- 予報図はこのサイトに載せない（気象業務法）。この方針は変えない。
- 利用者より: 「アプリもFletなので、Fletで静的サイトをつくるのとは相性がいいでしょう」。
  勉強会とアプリを、互いにつなぐ。

### URL

新しいページは `/Gfs-Guide/`（公開は `/gfs-guide/`）。

`/gfs/` にしない理由: 旧 URL の転送 `/Gfs/* …`（公開では `/gfs/*`）は空の続きにも合う
（本番で `/gfs/` がこの行で転送されていた）。Cloudflare Pages は、静的なファイルがあっても
転送を先に行う。そのため `/gfs/` にページを置くと、自分へ転送し続けてしまう。

転送は次のように替える。
- `"/Gfs /App/Forecast/ 301"` → `"/Gfs /Gfs-Guide/ 301"`
- `"/Gfs/* /App/Forecast/ 301"` → `"/Gfs/* /Gfs-Guide/ 301"`
- コメントも直す。

### 中身（templates/gfs/guide.html、`build_gfs_guide`）

- page_title: 「GFS（アメリカ海洋大気庁 NOAA）の天気図を見るには — 10日先までの数値予報」
- description:
  「GFS はアメリカ海洋大気庁（NOAA）の全球数値予報モデル。GFS の予報図を見られる公式のページと、
  10日先までの天気図を自分のパソコンで描く無料アプリ AIseed Weather を案内します。」
- og_image は `app`。
- 節:
  1. **GFS とは**（短く）
     - NOAA の NCEP が運用する全球の数値予報モデル。
     - 1 日 4 回（00・06・12・18 UTC）、0.25 度の格子で、16 日先（384 時間）まで。
     - 数字は NCEP の公式の説明（下のリンク）で確かめて書く。
  2. **このサイトの GFS の予報図は終わりました**
     - 以前は GFS の予報図（850 hPa 気温など）を載せていた。
     - 気象業務法のため、予報図の掲載をやめた。
  3. **GFS の予報図を見られる所**（外部リンク。2026-10-22 に応答 200 を確認）
     - NOAA/NCEP Model Analyses and Guidance（公式）: https://mag.ncep.noaa.gov/
       - 「GFS」を選び、地域とパラメーターを選ぶと見られる、と一言添える。
     - Windy: https://www.windy.com/
       - 画面右下のモデルの選択で GFS を選べる。
     - GFS の資料（NCEP、英語）: https://www.nco.ncep.noaa.gov/pmb/products/gfs/
     - 実装の時に、もう一度応答を確かめる。開けない物は載せない。
     - 外のサイトの中身や使い方は変わりうる。説明は一言にとどめる。
  4. **10日先までの天気図を、自分のパソコンで描く**（アプリへの入口）
     - AIseed Weather は、ヨーロッパ中期予報センター（ECMWF）の数値予報で、次の図を10日先まで描く。
       - 地上の気圧配置
       - 500 hPa 高度
       - 850 hPa 気温
       - ジェット気流
       - 降水量
     - 無料・オープンソース。
     - **GFS は描かない**ことを、はっきり書く。
     - Windows 版のボタン（I-1 の `_windows_button.html`）、「使い方」（/app/forecast/）、「アプリの紹介」（/app/）を並べる。
     - 画面の例（`APP_SHOTS` の `app_only` でないもの）を 1〜2 枚置く。
  5. 勉強会のお知らせ（I-2 の `_events.html`）を、ボタンの帯の次に出す。
- `app-pages.js` を読み込み、外へのリンクのクリックを記録する（/app/ と同じ）。
- サイトマップに /gfs-guide/ を足す。
- 文字は日本語。用語は正確に（hPa、UTC など）。

### I-3 (a) の見直し

GFS の言葉で来る人は、/gfs-guide/ で受ける。/app/forecast/ と検索で食い合わないよう、次のように直す。
- `/app/forecast/` の page_title は、もとの
  「数値予報の天気図を自分で描く（ECMWF・AIseed Weather の使い方）」に戻す。
- description は「ECMWF の10日先までの数値予報の天気図を、AIseed Weather で自分のパソコンに描く方法。」の趣旨にする。
  GFS の語は入れない。
- 冒頭の 2 段落目は、今の文（I-3 で直した物）のままでよい。
  ただし「GFS の予報図を見られる所は /gfs-guide/ に」とリンクを足す。

### I-2 の補い: 勉強会とアプリをつなぐ一文

- トップでは、I-3 (c) の行のまま。
- /app/ と /app/forecast/ と /gfs-guide/ の枠の最後に、次の 1 行を足す。
  「AIseed Weather と同じ Flet を使う勉強会です」
  - リンクは connpass へ。枠の題と同じ先でよい。

### 確かめ方（I-4 の分）

- dev で生成し、次を確かめる。
  - /gfs-guide/ が出る。
  - `_redirects` の `/gfs /gfs-guide/ 301` と `/gfs/* /gfs-guide/ 301` の行がある。
  - `/gfs-guide/` に合う転送の行が無い（自分へ戻らない）。
- 手元の転送の真似（`server/app.py`）で、次の 3 つが /gfs-guide/ に着くことを確かめる。
  - `/Gfs`
  - `/Gfs/`
  - `/Gfs/Temperature/850`
- `check_legacy_urls.py` の結果が、旧 GFS の行の行き先以外は前と同じであること。
- 375px の幅で、はみ出さない。
- 外部リンク 3 つの応答を、もう一度確かめる。

---

## 2026-12-03 の見直し

- 勉強会（10/25）は終わった。
  - `EVENTS` から、その 1 件を外す（表は空にする）。
  - お知らせの仕組み（`active_events`・`_events.html`）は、次の催しのために残す。
- I-4 で勉強会の枠に足す予定だった一文（「AIseed Weather と同じ Flet を使う勉強会です」）は、入れない。
  - /gfs-guide/ には `_events.html` の include だけを置く。表が空なら、何も出ない。
- I-3 (c) のトップのアプリへの一文も、枠ごと出ないので、そのままでよい。
