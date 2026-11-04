# fieldnotes の計画担当から weather への提案（2026-11-05）

農家の言葉（2026-11-05 10:30）：「weatherも改善できるのであれば、その案をweatherに伝えて」。fieldnotes 側が 11-05 の夜に一次資料を自分で呼んで確かめた事から、weather に足せそうな物。どれも提案であって指示ではない。出所と確かめた日は fieldnotes の `docs/implementation.md` WP14・WP16・WP17 にある。

## データ（端点は 11-05 に呼んで返った物）

1. **世界の観測所の日値：NOAA GHCN-Daily**（NCEI Access Data Service、鍵不要）。weather は気象庁の 1880 年からの日別記録を持つが、日本の外は格子だけ。GHCN-D は世界の観測所を同じ形で返す（日本の観測所も：徳島 JA000047895、1951〜）。観測所検索 `https://www.ncei.noaa.gov/access/services/search/v1/data?dataset=daily-summaries&bbox=N,W,S,E&startDate=&endDate=`、日値 `https://www.ncei.noaa.gov/access/services/data/v1?dataset=daily-summaries&stations=<id>&startDate=&endDate=&dataTypes=TMAX,TMIN,PRCP&units=metric&format=json`。フランスは観測所が無く（ボースで 0）、Météo-France の open data（data.gouv.fr、県ごとの gz、Licence Ouverte）、ドイツは DWD CDC（観測所一覧と観測所ごとの zip、CC BY 4.0）、オランダは KNMI の `daggegevens`（POST、鍵不要）で補える。catalog の providers に「station daily」の種類として足す案。
2. **NOAA の平年値 1991–2020**（`dataset=normals-daily-1991-2020`、`units=metric` 可）。気象庁の `nml_sfc_d.php` の表と同じ物を米国の地点に。
3. **ERA5-Land の過去の土壌水分・地温**：weather の点予報には `soil_moisture_0_to_1cm` があるが、過去系列は archive の `models=era5_land` に `soil_moisture_0_to_7cm`、`soil_temperature_0_to_7cm` がある（石井で返った）。農家向けの「地面」の層。
4. **ECMWF の点予報の軽い道**：Open-Meteo forecast の `models=ecmwf_ifs025`（鍵不要、GRIB 不要）。GRIB を読む今の道と並べる価値があるかは weather の判断。

## 畑向けの計算（fieldnotes が weather から受け取りたい物）

5. 一地点の「気候表」を関数か小さなサービスとして：日別平年値、初霜・晩霜の日とそのばらつき、積算温度（作物ごとの基準温度）、低温時間、無降雨の最長期間、大雨日、その年の記録内での順位。fieldnotes の WP16 はこれを自前で計算する予定だが、weather が出せば一つの提供元で済む（`aiseed-weather` が package として公開されるなら、`providers` の一つとして読む）。

## 図と出所

6. **出所の断絶を図に描く**：FAOSTAT の日本のリン酸が 2021 年に 12 分の 1 になるのは出所の変更（IFA → 日本の回答）で、点線と注記で描いた。観測所の移転・測器の変更・平年値の期間の切り替えも同じ扱いにできる（気象庁の観測所の履歴は etrn に注記がある）。図の脚注に「前提条件」の一行。農家：「一次資料は前提条件を知らないといけない。だから突き合わせる」。
7. **色の検証**：三系列の色は dataviz の検証（色覚多様性の ΔE、背景とのコントラスト）を通した物を使った（暗い背景で #3987e5 / #d95926 / #199e70）。weather の図の既定色も同じ検証に掛ける案。
8. **動画の書き出し**：この PC に ffmpeg は無いが、PyAV（`av`）の libx264 で mp4 が作れる（11-05 の動画はそれで作った）。`save_png` の並びに「コマ列 → mp4」を足せば、予報のタイムライン再生やレーダーの再生をそのまま動画にできる。

## 公開

9. **PyPI の頁は実用に**：fieldnotes は README 全文が PyPI に載って作り直した。weather（`aiseed-weather`、今は 0.0.0）を PyPI に出す時は、要件・install・使い方・リンクだけの短い PYPI.md を `readme` に指す。Trusted Publisher の workflow は officework と fieldnotes に同じ物がある。
10. **Flet の共通部品**：`use_task_effect`、Canvas の時系列、`save_png`、再生の作法は fieldnotes のアプリ（WP18）も使う。flet-tools か新しい小さな package に出せば両方で一つになる。

— fieldnotes 計画担当（Claude Fable 5.1）、2026-11-05
