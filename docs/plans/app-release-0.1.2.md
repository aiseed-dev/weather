# 配布版の改善（app-v0.1.2、設計）

2026-12-28。設計: Opus、実装: Sonnet。

## 経緯

- 利用者の依頼: 「アプリの配布版の改善をして」。
- 2026-10-17 に win11 で見つけた 8 点のうち、4・5・7・8 が残っている（1〜3 と 6 は 0.1.1 で直した）。
- 今日、設定が全部 `"none"` のアプリを 1366×768 で開いて確かめ、次も見つけた。
  - **組み立てが止まっている。** 12-28 の main への push は 3 回とも、Windows の「試験」で失敗した。
    サイトの試験が `tests/` に入り、CI に無い `jinja2` などを求めるため。タグを打っても配布版が作れない。
  - **`point_source = "none"` が効いていない。** `PointForecastView` は設定を見ずに Open-Meteo へ取りに行く。
    設定を見るのは、どこからも使われていない `services/point_forecast_service.py` だけ。
  - 地点予報が 3 時間ごとに自分で取り直す（決まりは「裏での取得をしない」）。
  - 「モデル」は `forecast_source = "none"` でも「取得」を押すよう案内し、押してから使えないと分かる。
  - 最初の画面がほぼ空白で、地点を足すには緯度経度を自分で調べて打つ必要がある。
  - 設定ファイルの説明が英語。

## 守ること

- 設定の画面は作らない。取得元を勧めない・選ばない（`first-run-setup`）。設定の読み直しのボタンも足さない。
- 取得は利用者の操作だけ（`user-action-fetch`）。画面を開いたときの取得は、`CLAUDE.md` が認めているので残す。
- 実装の前に読む skill: aiseed-conventions, flet-declarative, flet-component-basics, user-action-fetch,
  first-run-setup, open-meteo-access, ecmwf-data-access。読んだものを報告の最初に 1 行で書く。

---

## A. 組み立てを通す

- `tests/site/` を作り、サイトの試験 5 本（`test_data_portal`・`test_export_excel`・`test_export_months`・
  `test_export_tables`・`test_xlsx_write`）を `git mv` で移す。`parents[1]` は `parents[2]` に直す。
- `windows-app.yml`:
  - 試験は `python -m pytest -q tests --ignore=tests/site`。
  - `paths` に `"!tests/site/**"` を足す（サイトの試験の変更で組み立てを流さない）。
- `docs/web.md` と `docs/plans/daily-tables.md` の試験の場所を直す。
- 手元の `pytest tests` は、今までどおり全部を流す。

## B. 設定のとおりに動く

1. `PointForecastView`: `settings.point_source == NONE` なら、**通信を 1 つもしない**（予報・平年値・アンサンブル・
   気象庁の概況・地点の設定の一覧）。登録済みの地点があっても同じ。
   - 画面には、見出しと次の案内だけを出す。
     - 「地点予報は、設定で使わないことになっています。」
     - 「使うには、設定ファイルの point_source を "open_meteo" にして保存し、アプリを開き直してください。」
     - 「設定ファイルを開く」ボタン
     - 「気象庁のナウキャストと観測は、このまま使えます。」
2. 3 時間ごとの取り直し（`_periodic_refresh_loop`）を消す。「再取得」と「最終更新」は残す。
3. `MapView`: `forecast_source == NONE` なら、最初から `disabled` の画面にする。同じ形の案内と
   「設定ファイルを開く」ボタンを出す。通信はしない。
4. 使われていない `services/point_forecast_service.py` を消す（`open-meteo-access` skill に記述があれば直す）。
5. 案内は共通の部品 1 つにする（`components/source_disabled.py`）。設定ファイルを開く処理は
   `about_button.py`・`usage_notice.py`・`app.py` にも同じものがあるので、1 つの部品にまとめる。

## C. 始めやすくする

1. **設定ファイルの説明を日本語にする**（`_TEMPLATE`）。
   - 鍵の名前と値は変えない。取得元は全部 `"none"` のまま。
   - 「← recommended」をやめ、事実だけを書く（日本からの速さ・容量・必要な物）。どれが良いとは書かない。
   - Windows の人が最初に読む物なので、短くする。場所の説明には Windows のパスも書く。
   - `accept_attribution` は、今どこでも使われていない。鍵は残し、「書き出しの機能ができたときに使う」と事実を書く。
2. **地点を名前で選べるようにする。**
   - `src/aiseed_weather/data/places.json`（新規、アプリに同梱）。`tools/make_places.py` で作る。
     - 元は `WeatherStatic/stations/amedastable.json`（1,286 地点）と `WeatherStatic/master/world_cities.json`（516 都市）。
     - 1 件は `[名前, かな, 緯度, 経度, タイムゾーン, 補足]`。緯度経度は小数 4 桁。補足は国名（日本は「アメダス」）。
     - 同じ名前の地点があるので、選ぶ行には緯度経度も出す。出典は JSON の `_meta` に書く。
   - `models/places.py`: 読み込みと検索（純粋な関数）。漢字・かな（ひらがなでもカタカナでも）の前方一致を先に、
     部分一致を後に、最大 20 件。
   - 「地点を追加」の画面:
     - いちばん上に「地名で探す」の欄。打つと候補が下に並び、押すと、名前・緯度・経度・タイムゾーンが下の欄に入る。
       そのまま直せる。候補の欄は高さを決めてスクロールさせる。
     - 無い場所は、今までどおり緯度経度で足せる。
   - wheel に JSON が入ること（`flet build` は wheel を作って入れる）を確かめる。
3. 地点がまだ無いときの画面は、中央に寄せ、「場所を追加」のボタンも中央に置く。
   説明は「地名で選ぶか、緯度経度を入力します。」に直す。
4. 地点予報の画面に、ほかのタブと同じ余白を付ける（今は左上が窓の端に付いている）。

## D. 開発用の見た目をなくす

1. 下の帯の「ターミナル」「ログ」（どちらも準備中の説明だけ）を消す。
   - 「取得状況」は、取得の項目が 1 つでもあるときだけ出す。開く・閉じる矢印も同じ。
   - 「このアプリについて」のボタンは、いつも出す。
2. 週間予報の札を、画面の幅いっぱいに均等に広げる（最小 92px。入りきらない幅では今までどおり横にスクロール）。
3. 「週間天気予報 (Asia/Tokyo)」と時間別の見出し: 地点のタイムゾーンが `Asia/Tokyo` なら何も付けない。
   ほかの地点は「（現地時刻 Europe/London）」と付ける。
4. PNG の保存ボタンは、概要（保存する図が無い）のときは出さない。説明は「図を PNG で保存」にする。
5. アメダスの表: 自動で選ぶときは、**気温を測っている近い 3 地点**にする（スナップショットに `temp` がある地点）。
   利用者が選んだ地点は替えない。気温の無い地点の名前には「（雨量のみ）」を付ける。
   付けるのは `temp`・`humidity`・`wind_speed` が全部無く、`prcp_1h` があるときだけ。

## E. 困ったときと、新しい版

1. **記録のファイル。** 配布版（`build_kind() == "release"`）だけ、`user_log_dir("aiseed-weather")/app.log` にも書く。
   `RotatingFileHandler` で 1MB × 2 本。開発の実行では書かない。書けなくてもアプリは動く。
   設定する場所は `desktop/src/main.py`（本体の読み込みの失敗も残すため、本体を読み込む前）。
   - 「このアプリについて」に「記録のファイルを開く」を足す（配布版で、ファイルがあるときだけ）。
   - 起動に失敗した画面にも、記録のファイルの場所を出す。
2. **新しい版の確かめ。** 「このアプリについて」に「新しい版を確かめる」ボタン。**押したときだけ** GitHub を引く。
   - `services/app_update.py`（Flet を使わない）。引き先と選び方は `WeatherStatic/weatherlib/app_release.py` と同じ。
     版は数字の組で比べる。User-Agent は `usage_report.user_agent()`。
   - 結果は 1 行:「新しい版 0.1.3 があります」＋入手先（`SITE_URL`）、「いちばん新しい版です」、「確かめられませんでした: 理由」。
   - 手元の実行（版が `0.0.0.dev…`）では、いちばん新しい版の番号だけを出す。

## 文書

`docs/windows-app.md`、`first-run-setup`・`aiseed-conventions`・`user-action-fetch`・`open-meteo-access` の各 skill を、
変えた動きに合わせる。`docs/windows-app.md` に「0.1.2 で変えたこと」（リリースの説明に使える短い一覧）を足す。

## 今回しないこと

- 署名（SmartScreen の警告）。費用か審査が要るので、利用者が決める。
- 最初の起動を速くすること。Python の変換済みファイルは、Flet 1.2.2 の既定で入る。
  効いているかは win11 で測ってから決める。
- 新しい機能（保留中）。

## 試験と確かめ方

- 試験を足す:
  - B: `none` のとき `PointForecastView` と `MapView` が通信をしない（HTTP を全部失敗させる差し替えで確かめる）。
  - C: テンプレートが TOML として読め、取得元が全部 `none`、値の一覧が enum と一致。地名の検索（漢字・ひらがな・
    カタカナ・同名・該当なし）。
  - D: アメダスの自動の選び方と「（雨量のみ）」。見出しのタイムゾーン。
  - E: 版の比べ方、新しい版の選び方、通信の失敗、記録のファイルが開発の実行で作られないこと。
- CI と同じ部品だけの環境でも流す: `~/.local/share/weather-work/ci/venv/bin/python`
  （`PYTHONUTF8=1 PYTHONPATH=src … -m pytest -q tests --ignore=tests/site`）。
- 画面は web で開いて 1366×768 と 1280×800 で見る。設定とキャッシュは `XDG_CONFIG_HOME`・`XDG_CACHE_HOME` で分け、
  `usage_report = false`、`FLET_SERVER_IP=127.0.0.1` にする。
  本物の `~/.config/aiseed-weather` と `~/.cache/aiseed-weather` には触らない。
- Windows では、push の後の GitHub Actions の組み立てと、win11 での起動で確かめる。

---

## F. 追加（実装の後の確かめで見つけた分）

1. **気象庁の府県天気予報の札が一度も出ない。** `resolve_area` が 7 桁の class20 と 5 桁のアメダス番号を
   突き合わせていて、1 件も一致しない。次の決め方に替える。
   - 対応表 `https://www.jma.go.jp/bosai/forecast/const/forecast_area.json` を使う。
     形は `{府県予報区: [{"class10": …, "amedas": [番号…], "class20": …}, …]}`（58 区、代表のアメダス 173 地点）。
     取り方・置き方・古さの扱いは `area_table()` と同じ（`jma/forecast/forecast_area.json`、`jma_endpoints` に URL）。
   - 決め方: 地点にいちばん近いアメダスを探し、その番号の**頭 2 桁が同じ**代表の中で、いちばん近いものの
     class10 と府県予報区にする。頭 2 桁は府県（北海道は地方）なので、県境の向こうの代表を選びにくい。
     同じ 2 桁の代表が無ければ、全部の代表から選ぶ。アメダスの表に無い番号の代表（今は 2 つ）は飛ばす。
   - `distance_km` は、選んだ代表までの距離。
   - 確かめた結果（Opus、12-28）: 徳島→徳島県 北部、日和佐→徳島県 南部、府中（東京）→東京地方、尾道→広島県 南部、
     奄美→奄美地方、石垣→石垣島地方、父島→小笠原諸島、高山→飛騨地方。
     町田は、いちばん近いアメダスが相模原なので神奈川県になる。地点の設定で直せるので、そのままにする。
   - 試験は、この対応表の一部を写した作り物で行う。札が画面に出ることも確かめる。
2. **同じ名前の地点。** 地点は名前で区別しているので、同じ名前を足すと混ざる（府中は 2 つある）。
   - 足す地点の名前がもうあるとき: 緯度経度が同じ（小数 4 桁）なら足さずに「この地点は登録済みです」と出す。
     違うなら、名前の後ろに「（34.57, 133.24）」の形で緯度経度を付けて足す。
3. **ERA5 の設定。** `historical_source` を使う機能はまだ無い。テンプレートの説明に「今はまだ、使う機能がありません。」と書き、
   最初の画面の案内からも `historical_source` を外す（鍵と値は変えない）。
