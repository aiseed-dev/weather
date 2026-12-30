"""配っているデータの定義（1 か所だけ）。

ページ（/data/）・/data/catalog.json・/llms.txt・各 .md・schema.org の JSON-LD は、
すべてここから作る（weatherlib/portal.py）。説明を 2 か所に手で書くと必ずずれるので、
列の名前・単位・欠測の意味・注意・例は、ここ（日別の列は export_tables.py）にしか書かない。
ファイルを作る側（export_normals.py・export_stations.py・generate_status.py）も、
列の名前をここから取る。

**期間・地点数・大きさ・最終更新は、ここには書かない。** 生成のときに実物のファイルから
数える。雨だけの地点や日照のように、項目ごとに始まりが大きく違うため。
"""
from __future__ import annotations

import os

import export_tables


def _base(env: str, default: str) -> str:
    return (os.environ.get(env, "").strip() or default).rstrip("/")


# ページの URL の元と、プログラムが読むデータファイルの URL の元は、別の設定にする。
# weather.time-j.net（Pages の独自ドメイン）は Python の標準の User-Agent を断る設定を外せないので、
# データファイルは後で R2（data.time-j.net）から配る見込み。そのときは WEATHER_DATA_BASE だけを変える
# （相対パス daily/…・normals/…・stations.json は同じ）。catalog.json・llms.txt・.md・JSON-LD・例の
# コードに書くデータファイルの URL は、すべて DATA_BASE から作る
SITE_ORIGIN = _base("WEATHER_SITE_ORIGIN", "https://weather.time-j.net")
DATA_BASE = _base("WEATHER_DATA_BASE", "https://weather.time-j.net/data")
# 1 時間ごとの値は本数が多く Pages に入らないので、R2 に置く（export_hourly.py → cf-publish r2）。
# WEATHER_HOURLY_BASE を空の文字で設定すると、一覧とダウンロードの頁に出さない
HOURLY_BASE = os.environ.get("WEATHER_HOURLY_BASE", "https://data.time-j.net/hourly").strip().rstrip("/")


def data_url(rel: str) -> str:
    """データファイルの URL。rel は data/ からの相対パス。"""
    return f"{DATA_BASE}/{rel}"


SCHEMA_VERSION = 3
SITE_NAME = "個人開発気象統計"
# 変更の記録（新しいものを上に）。列や URL を変えたら SCHEMA_VERSION を上げて足す
CHANGES = (
    ("2026-12-30", 3, "1 時間ごとの値の NetCDF（月ごと・地点ごと）と Excel（地点ごと）、一覧の files.json を追加。"
                      "地点 × 年の CSV は案内から外した（URL はそのまま使える）"),
    ("2026-12-28", 2, "月ごとの NetCDF、平年値の NetCDF、Excel を追加。stations.csv・station_changes.csv・"
                      "daily/stations.csv・平年値の CSV をやめた（NetCDF・JSON・Excel に替えた）"),
    ("2026-12-28", 1, "平年値（月・年・日・時刻別）、観測所の一覧、1 地点の JSON、catalog.json、llms.txt を追加"),
)
PROMISES = (
    "URL と列の名前は変えません。列は足すことはあっても、消したり、意味を変えたりしません。",
    "変えるときは「変更の記録」に書き、catalog.json の schema_version を上げます。",
    "値は変わることがあります。直近の月は、気象庁の確定作業のあと（翌月の初め）に確定値へ置き換わります。"
    "気象庁が過去の値を訂正することもあります。",
)

QUALITY_EXCLUDE_MAX = 4          # 品質がこれ以下の値は、統計に使わない（サイトの決まり。history.py と同じ）

SOURCE_NAME = "気象庁ホームページ"
SOURCE_URL = "https://www.jma.go.jp/"
TERMS_URL = "https://www.jma.go.jp/jma/kishou/info/coment.html"
LICENSE = ("公共データ利用規約（第1.0版）に準拠（気象庁ホームページのコンテンツ）。"
           "利用・再配布の際は出典と、編集・加工したデータであることを記載すること")
ATTRIBUTION = ("出典: 気象庁ホームページ (https://www.jma.go.jp/) / 気象庁のデータを編集・加工した"
               "ものです。編集・加工の責任は AIseed にあります。")
NOT_FOR_SAFETY = "警報・注意報などの防災情報は扱っていません。防災の判断には使わないでください。"

# 出典の書き方の例（記事・グラフに使うとき）。{what} はデータの名前
CITATION = "出典: 気象庁ホームページ（https://www.jma.go.jp/）の{what}を加工して作成"
CITATION_ESTIMATE = ("時刻別の平年値は、気象庁の観測データをもとに weather.time-j.net が計算した推定値です"
                     "（気象庁の平年値ではありません）。出典: 気象庁ホームページ（https://www.jma.go.jp/）")

# すべてのデータに共通の決まり
CONVENTIONS = {
    "station_code": (
        "地点番号（station_code）は整数です。5 桁（47 で始まる）は気象台・測候所などの官署で、"
        "国際地点番号と同じです。4 桁以下はアメダスの地点の番号です（気象庁の「過去の気象データ検索」では "
        "0 で埋めた 4 桁。ここでは整数なので先頭の 0 がありません）。"),
    "amedas": (
        "アメダス番号（amedas）は 5 桁の別の番号です（例: 東京は station_code 47662、アメダス番号 44132）。"
        "10 分値と amedas-latest.json の鍵はこちらです。移転などで変わることがあるので、長い期間の統計には"
        f" station_code を使います。対応は {data_url('stations.json')} にあります。"),
    "missing": ("値がないところは、NetCDF では欠測値（_FillValue）、Excel では空欄、Parquet・JSON では null です。"
                "0 ではありません。"),
    "quality": (
        "日別値の品質（_q の列）: 8 = 正常値、5 = 準正常値、4 = 資料不足値。4 以下は、平均や順位の計算から"
        "外します（_q が空欄の値は使えます）。10 分値の _q は意味が違い、0 が正常です。"),
    "time": "日付と時刻はすべて日本時間（JST, UTC+9）です。",
    "units": "気温は ℃、降水量は mm、日照は時間。",
    "terms": (
        "日数の数え方: 猛暑日は tmax >= 35、真夏日は tmax >= 30、夏日は tmax >= 25、冬日は tmin < 0、"
        "真冬日は tmax < 0（気象庁の用語と同じ）。"),
}

# 使う人が「何をしたいか」から引ける早見
GOALS = (
    ("1 つの地点の昔の気温・降水量を調べる", "daily", "地点ごとの NetCDF（stations/{code}.nc）・Excel（{code}.xlsx）"),
    ("ある月の全国の地点を比べる", "daily", "月ごとの NetCDF（months/{yyyy}-{mm}.nc）・Excel"),
    ("ある 1 年の全国の地点を比べる", "daily", "年ごとの NetCDF（years/{year}.nc）・Parquet"),
    ("1 時間ごとの値を調べる", "hourly",
     "地点ごとの NetCDF（stations/{code}.nc）・Excel（{code}.xlsx）、全国は月ごとの NetCDF（months/{yyyy}-{mm}.nc）"),
    ("平年と比べる（平年差を出す）", "normals", "normals.nc・daily.parquet を station_code で結ぶ"),
    ("時刻ごとの平年（当サイトの推定）と比べる", "normals-hourly", "hourly.parquet"),
    ("この 9 日より前の 10 分値を見る", "amedas-10min", "半月ごとの NetCDF"),
    ("いまの値を知る", "latest", "amedas-latest.json"),
    ("地点の番号・名前・位置を調べる", "stations", "stations.json・stations.xlsx"),
)

# ---------------------------------------------------------------- 列の定義

def _col(name, meaning, unit="", type_="", missing="値がない"):
    return {"name": name, "type": type_, "unit": unit, "meaning": meaning, "missing": missing}


DAILY_COLUMNS = tuple(dict(c) for c in export_tables.COLUMNS)      # 定義は export_tables.py

_CODE = _col("station_code", "気象庁の地点番号（日別の表と結ぶ鍵）", type_="int32", missing="なし")
_NAME = _col("station_name", "地点の名前", type_="string", missing="なし")
NORMAL_ELEMENTS = ("tavg", "tmax", "tmin", "precip", "sun")


def _normal_cols(how_temp: str, how_sum: str) -> tuple[dict, ...]:
    return (
        _col("tavg", f"日平均気温の平年値（{how_temp}）", "℃", "float64"),
        _col("tmax", f"日最高気温の平年値（{how_temp}）", "℃", "float64"),
        _col("tmin", f"日最低気温の平年値（{how_temp}）", "℃", "float64"),
        _col("precip", f"降水量の平年値（{how_sum}）", "mm", "float64"),
        _col("sun", f"日照時間の平年値（{how_sum}）", "時間", "float64"),
    )


NORMALS_MONTHLY_COLUMNS = (_CODE, _NAME, _col("month", "月（1〜12）", type_="int8", missing="なし"),
                           *_normal_cols("その月の平均", "その月の合計"))
# 気象庁は年の値を月の値と別に求める（使う年が違うことがある）ので、12 か月の合計と少し合わない地点がある
NORMALS_ANNUAL_COLUMNS = (_CODE, _NAME, *_normal_cols(
    "1 年の平均", "1 年の合計。気象庁が年として出した値で、12 か月の合計とは少し違うことがある"))
NORMALS_DAILY_COLUMNS = (_CODE, _NAME, _col("month", "月（1〜12）", type_="int8", missing="なし"),
                         _col("day", "日（1〜31）", type_="int8", missing="なし"),
                         *_normal_cols("その月日の値", "その月日の 1 日の量"))
NORMALS_HOURLY_COLUMNS = (
    _CODE, _NAME, _col("month", "月（1〜12）", type_="int8", missing="なし"),
    _col("day", "日（1〜31）", type_="int8", missing="なし"),
    *(_col(f"h{h:02d}",
           ("翌日 0 時の気温の平年（当サイトの推定）" if h == 24 else
            f"{h} 時（正時）の気温の平年（当サイトの推定）"), "℃", "float64") for h in range(1, 25)),
)

STATIONS_COLUMNS = (
    _col("station_code", "地点番号（日別・平年値と結ぶ鍵）", type_="int", missing="なし"),
    _col("amedas", "アメダス番号（5 桁。10 分値の鍵）", type_="string"),
    _col("name", "地点の名前", type_="string", missing="なし"),
    _col("kana", "読み（カタカナ）", type_="string"),
    _col("romaji", "ローマ字（いま観測している地点だけ）", type_="string"),
    _col("pref", "府県・地方", type_="string"),
    _col("lat", "緯度", "度", "float"),
    _col("lon", "経度", "度", "float"),
    _col("alt", "標高", "m", "float"),
    _col("type", "気象庁のアメダス地点一覧（amedastable.json）の種別の記号（そのまま）", type_="string"),
    _col("active", "いまも観測していれば true", type_="bool", missing="なし"),
    _col("first", "日別値の最初の日（どの項目かは問わない。項目ごとの期間は /data/station/{code}.json）",
         type_="date", missing="日別値がない"),
    _col("last", "日別値の最後の日", type_="date", missing="日別値がない"),
    _col("tmax_first", "日最高気温の値がある最初の日", type_="date", missing="気温の値がない"),
    _col("precip_first", "降水量の値がある最初の日", type_="date", missing="降水量の値がない"),
    _col("sun_first", "日照時間の値がある最初の日", type_="date", missing="日照時間の値がない"),
    _col("has_daily", "日別値のファイルがあれば true", type_="bool", missing="なし"),
    _col("has_normals", "平年値があれば true", type_="bool", missing="なし"),
    _col("has_normals_hourly", "時刻別の平年（当サイトの推定）があれば true", type_="bool", missing="なし"),
    _col("page", "このサイトの地点のページの URL", type_="string", missing="ページがない"),
    _col("jma_url", "気象庁の「過去の気象データ検索」の、その地点の URL", type_="string", missing="分からない"),
)
CHANGES_COLUMNS = (
    _col("station_code", "地点番号", type_="int", missing="なし"),
    _col("amedas", "この期間のアメダス番号", type_="string", missing="なし"),
    _col("valid_from", "当サイトがこの番号を記録し始めた日時（日本時間）", type_="string"),
    _col("valid_to", "この番号が使われなくなったと記録した日時。空欄はいまも有効", type_="string",
         missing="いまも有効"),
)

# amedas-latest.json の "stations" の中身（配列の順番そのもの。generate_status.py が使う）
LATEST_FIELDS = (
    _col("name", "地点の名前", missing="なし"),
    _col("pref", "府県・地方"),
    _col("url", "このサイトの地点のページ（サイト内の URL）", missing="ページがない"),
    _col("temp", "いまの気温（10 倍の整数）", "0.1℃", "int"),
    _col("tmax", "今日ここまでの最高気温（10 倍の整数）", "0.1℃", "int"),
    _col("tmax_at", "最高気温が出た時刻", type_="string"),
    _col("tmin", "今日ここまでの最低気温（10 倍の整数）", "0.1℃", "int"),
    _col("tmin_at", "最低気温が出た時刻", type_="string"),
    _col("wdir", "風向（0 = 静穏、1 = 北北東 … 16 = 北）", "16方位", "int"),
    _col("wind", "風速（10 倍の整数）", "0.1m/s", "int"),
    _col("precip1h", "前 1 時間の降水量（10 倍の整数）", "0.1mm", "int"),
    _col("precip24h", "前 24 時間の降水量（10 倍の整数）", "0.1mm", "int"),
    _col("snow", "積雪の深さ（毎正時の値）", "cm", "int"),
    _col("tnorm", "この時刻の平年気温（10 倍の整数）。当サイトが時別値から計算した推定で、"
                  "気象庁の平年値ではない", "0.1℃", "int", "推定が無い地点"),
)
LATEST_UNITS = ("気温・風速・降水量は 10 倍の整数、積雪は cm。風向は 0=静穏、1=北北東 … 16=北。"
                "tnorm はこの時刻の平年気温の推定（10 倍の整数。当サイトが時別値から計算したもので、"
                "気象庁の平年値ではない。無い地点は null）")

# 10 分値の NetCDF の変数の意味（単位と倍率は実物のファイルから読む）
AMEDAS_VARIABLES = {
    "temp": "気温", "humidity": "相対湿度", "pressure": "現地気圧", "normalPressure": "海面気圧",
    "precipitation10m": "前 10 分の降水量", "precipitation1h": "前 1 時間の降水量",
    "precipitation3h": "前 3 時間の降水量", "precipitation24h": "前 24 時間の降水量",
    "sun10m": "前 10 分の日照時間", "sun1h": "前 1 時間の日照時間", "wind": "風速",
    "windDirection": "風向（16 方位の番号）", "visibility": "視程", "snow": "積雪の深さ",
    "snow1h": "前 1 時間の降雪量", "snow6h": "前 6 時間の降雪量", "snow12h": "前 12 時間の降雪量",
    "snow24h": "前 24 時間の降雪量", "weather": "天気（気象庁の番号）",
}

STATION_JSON_FIELDS = (
    ("station_code・name・pref・lat・lon・alt・amedas・active", "観測所の情報"),
    ("elements", "項目（tmax・tmin・tavg・precip・sun）ごとの、値のある期間と日数（品質 4 以下を除く）"),
    ("normals_monthly", "月別と年の平年値 1991〜2020（気象庁）。無ければ null"),
    ("recent", "日別値の直近 30 日。columns が列の名前、rows が行"),
    ("records", "日別の記録。tmax_highest（日最高気温の高い順）・tmin_lowest（日最低気温の低い順）・"
                "precip_highest（日降水量の多い順）のそれぞれに、period（計算に使った期間）と "
                "list（value と date の上位 10 件）。当サイトの計算で、気象庁の「観測史上」ではない"),
    ("files", "この地点のファイルの URL"),
)

# ---------------------------------------------------------------- データセット

# 例のコードの {data} はデータファイルの URL の元（DATA_BASE）。{…} の他の名前は生成のときに実物から入る。
# pandas には名乗り（User-Agent）を付ける。Python の標準の名乗りは、配信元で断られることがある
_UA = 'ua = {{"User-Agent": "my-analysis"}}   # 名乗りを付ける（Python の標準の名乗りは断られることがある）'

DATASETS = (
    {
        "id": "daily", "title": "日別の観測データ", "page": "data/daily/", "md": "data/daily/index.md",
        "summary": "気象庁の観測所の日別値（最高・最低・平均気温、降水量、日照時間）。廃止地点を含む。",
        "update": "毎日（直近の月は、翌月の初めに気象庁の確定値へ置き換わる）",
        "source": "気象庁「過去の気象データ」の日別値と「最新の気象データ」",
        "processing": "形式の変換と、年ごと・地点ごとの集約。tavg_q が空欄の日の tavg は、当サイトが毎正時の気温から計算した値。",
        "citation": CITATION.format(what="日別の観測データ"),
        "columns": DAILY_COLUMNS,
        "notes": (
            "その地点のその日の気温・降水量・日照がどれも無いときは、行そのものがありません。",
            "同じ地点番号でも、観測所の移転や測器の交換で、前後の値をそのまま比べられないことがあります。",
            "品質（_q）が 4 以下の値は、平均や順位の計算に使わないでください。",
            "始まりの日は地点と項目で大きく違います。下の「項目ごとの期間」を確かめてください。",
            "polars の read_parquet に URL を直接渡すと失敗します（配信が部分読みに対応していないため）。"
            "ダウンロードしてから読んでください。",
        ),
        "examples": (
            {"title": "xarray で 1 つの地点（東京 47662）を読む", "lang": "python", "code":
                'import urllib.request\nimport xarray as xr\n\n'
                'req = urllib.request.Request("{data}/daily/stations/{code}.nc",\n'
                '                             headers={{"User-Agent": "my-analysis"}})\n'
                'open("{code}.nc", "wb").write(urllib.request.urlopen(req).read())   # 丸ごと取ってから開く\n'
                'ds = xr.open_dataset("{code}.nc").isel(station=0)\n'
                'print(ds[["tmax", "tmin", "precip"]].to_dataframe()[["tmax", "tmin", "precip"]].tail())'},
            {"title": "xarray で、ある月の 1 つの府県の最高気温を読む", "lang": "python", "code":
                'import json, urllib.request\nimport xarray as xr\n\n'
                'def get(path):\n'
                '    req = urllib.request.Request("{data}/" + path, headers={{"User-Agent": "my-analysis"}})\n'
                '    name = path.rsplit("/", 1)[-1]\n'
                '    open(name, "wb").write(urllib.request.urlopen(req).read())   # 丸ごと取ってから開く\n'
                '    return name\n\n'
                'ds = xr.open_dataset(get("daily/months/{month}.nc"))          # 全地点 × 1 か月\n'
                'listed = json.load(open(get("stations.json"), encoding="utf-8"))["stations"]\n'
                'codes = [s["station_code"] for s in listed if s["pref"] == "{pref}"]   # 府県はファイルの外にある\n'
                'one = ds.isel(station=ds["station_code"].isin(codes).values.nonzero()[0])\n'
                'tmax = one["tmax"].where(~(one["tmax_q"] <= 4)).max("time")      # 資料不足値は除く\n'
                'for name, v in zip(one["station_name"].values, tmax.values):\n'
                '    print(name, round(float(v), 1))'},
            {"title": "pandas で 1 年分（全地点）を読む（pyarrow が要ります）", "lang": "python", "code":
                "import pandas as pd\n\n" + _UA + '\n'
                'url = "{data}/daily/years/{year}.parquet"\n'
                'df = pd.read_parquet(url, storage_options=ua)\n'
                'print(df[df["station_code"] == {code}]["tmax"].max())   # その年のいちばん高い気温'},
            {"title": "年をまたいで読む（猛暑日の日数）", "lang": "python", "code":
                "import pandas as pd\n\n" + _UA + '\n'
                'base = "{data}/daily/years"\n'
                'df = pd.concat(\n'
                '    pd.read_parquet(f"{{base}}/{{y}}.parquet", storage_options=ua,\n'
                '                    filters=[("station_code", "==", {code})])\n'
                '    for y in range({year0}, {year1}))\n'
                'df = df[df["tmax_q"].isna() | (df["tmax_q"] > 4)]        # 資料不足値は数えない\n'
                'print((df["tmax"] >= 35).groupby(pd.to_datetime(df["date"]).dt.year).sum())'},
            {"title": "DuckDB で、猛暑日が多かった地点", "lang": "python", "code":
                'import duckdb\n\n'
                'duckdb.sql("""\n'
                '    SELECT station_code, station_name, count(*) AS days\n'
                "    FROM '{data}/daily/years/{year}.parquet'\n"
                '    WHERE tmax >= 35 AND (tmax_q IS NULL OR tmax_q > 4)\n'
                '    GROUP BY ALL\n'
                '    ORDER BY days DESC, station_code\n'
                '    LIMIT 10\n'
                '""").show()'},
            {"title": "xarray で、ある年の最高気温が高かった地点を、府県と緯度経度つきで出す", "lang": "python", "code":
                'import json, urllib.request\nimport xarray as xr\n\n'
                'def get(path):\n'
                '    req = urllib.request.Request("{data}/" + path, headers={{"User-Agent": "my-analysis"}})\n'
                '    name = path.rsplit("/", 1)[-1]\n'
                '    open(name, "wb").write(urllib.request.urlopen(req).read())   # 丸ごと取ってから開く\n'
                '    return name\n\n'
                'ds = xr.open_dataset(get("daily/years/{year}.nc"))\n'
                'listed = json.load(open(get("stations.json"), encoding="utf-8"))["stations"]\n'
                'pref = {{s["station_code"]: s["pref"] for s in listed}}\n'
                'ds["top"] = ds["tmax"].where(~(ds["tmax_q"] <= 4)).max("time")      # 資料不足値は除く\n'
                'for i in ds["top"].fillna(-999).values.argsort()[::-1][:10]:\n'
                '    s = ds.isel(station=i)\n'
                '    code = int(s["station_code"])\n'
                '    print(s["station_name"].item(), pref.get(code), float(s["lat"]), float(s["lon"]), round(float(s["top"]), 1))'},
            {"title": "NetCDF を読む（ファイルをダウンロードしてから）", "lang": "python", "code":
                'import netCDF4\nfrom datetime import date, timedelta\n\n'
                'ds = netCDF4.Dataset("{code}.nc")      # scale_factor と _FillValue は自動で適用される\n'
                'days = [date(1870, 1, 1) + timedelta(days=int(t)) for t in ds["time"][:]]\n'
                'print(days[-1], ds["tmax"][0, -1], ds["precip"][0, -1])   # 欠測はマスクされる'},
        ),
    },
    {
        "id": "normals", "title": "平年値（1991〜2020 年）", "page": "data/normals/",
        "md": "data/normals/index.md",
        "summary": "気象庁の平年値 1991〜2020（月別・年・日別）。日別の観測データと同じ列の名前なので、結べば平年差が出せる。",
        "update": "平年値は 10 年ごとの更新（次は 2031 年ごろ）",
        "source": "気象庁の平年値（一括ダウンロードのファイル）",
        "processing": "形式の変換だけ。単位を ℃・mm・時間（小数 1 桁）にそろえ、品質が基準に満たない値は空欄にした。",
        "citation": CITATION.format(what="平年値（1991〜2020年）"),
        "columns": NORMALS_MONTHLY_COLUMNS,
        "notes": (
            "元の平年値に無い要素は空欄です（列は残しています）。",
            "アメダスの地点の平年値は、官署より資料の年数が短いことがあります。",
            "日最高・最低気温の平年値は、時刻別の平年（当サイトの推定）の最高・最低とは一致しません。",
        ),
        "examples": (
            {"title": "xarray で、ある地点の月別の平年値を読む", "lang": "python", "code":
                'import urllib.request\nimport xarray as xr\n\n'
                'def get(path):\n'
                '    req = urllib.request.Request("{data}/" + path, headers={{"User-Agent": "my-analysis"}})\n'
                '    name = path.rsplit("/", 1)[-1]\n'
                '    open(name, "wb").write(urllib.request.urlopen(req).read())   # 丸ごと取ってから開く\n'
                '    return name\n\n'
                'n = xr.open_dataset(get("normals/normals.nc"))\n'
                'one = n.isel(station=list(n["station_code"].values).index({code}))\n'
                'for v in ("tavg_month", "tmax_month", "tmin_month", "precip_month"):\n'
                '    print(v, one[v].values.round(1))              # 1〜12 月'},
            {"title": "ある年の月平均気温を平年と比べる", "lang": "python", "code":
                'import urllib.request\nimport xarray as xr\n\n'
                'def get(path):\n'
                '    req = urllib.request.Request("{data}/" + path, headers={{"User-Agent": "my-analysis"}})\n'
                '    name = path.rsplit("/", 1)[-1]\n'
                '    open(name, "wb").write(urllib.request.urlopen(req).read())   # 丸ごと取ってから開く\n'
                '    return name\n\n'
                'd = xr.open_dataset(get("daily/stations/{code}.nc")).isel(station=0).sel(time="{year}")\n'
                't = d["tavg"].where(~(d["tavg_q"] <= 4))             # 資料不足値を除く\n'
                'm = t.groupby("time.month")\n'
                'n = xr.open_dataset(get("normals/normals.nc"))\n'
                'n = n["tavg_month"].isel(station=list(n["station_code"].values).index({code}))\n'
                'print((m.mean() - n).round(1).to_series())           # 平年差\n'
                'print(m.count().to_series())                         # 使った日数'},
            {"title": "DuckDB で、日ごとの平年差", "lang": "python", "code":
                'import duckdb\n\n'
                'duckdb.sql("""\n'
                '    SELECT d.date, d.tmax, n.tmax AS normal, round(d.tmax - n.tmax, 1) AS diff\n'
                "    FROM '{data}/daily/years/{year}.parquet' AS d\n"
                "    JOIN '{data}/normals/daily.parquet' AS n\n"
                '      ON n.station_code = d.station_code\n'
                '     AND n.month = month(d.date) AND n.day = day(d.date)\n'
                '    WHERE d.station_code = {code}\n'
                '    ORDER BY d.date DESC\n'
                '    LIMIT 10\n'
                '""").show()'},
        ),
    },
    {
        "id": "normals-hourly", "title": "時刻別の気温の平年（当サイトの推定）",
        "page": "data/normals/", "md": "data/normals/hourly.md",
        "summary": "毎正時の気温の平年を、当サイトが時別値から計算した推定。気象庁の平年値ではない（気象庁は時刻別の平年値を出していない）。",
        "update": "時別値がそろった地点を足したとき",
        "source": "気象庁の日別平年値と、時別値（過去の気象データ）",
        "processing": (
            "当サイトの計算: 時刻 h の平年 = 日平均気温の平年値（気象庁）＋ 時別値から求めた日変化の偏差（"
            "その時刻の値 − その日の 24 時間平均）を暦日の方向になめらかにしたもの × 日較差の比（±30% まで）。"
            "24 個の値の平均は、日平均気温の平年値と一致する。日変化は、地点により 1991〜2020 年の全日か、"
            "そのうち 10 年の標本日から求めている（地点数は下の表）。"),
        "citation": CITATION_ESTIMATE,
        "columns": NORMALS_HOURLY_COLUMNS,
        "notes": (
            "気象庁の平年値ではありません。当サイトが計算した推定値です。",
            "h24 は翌日 0 時の値です。",
            "推定の最高は、日最高気温の平年値より低くなります（正時の瞬間の値で、最高の時刻が日ごとにずれるため）。",
            "観測所の移転の前後で日変化の形が違う地点がありえます。",
        ),
        "examples": (
            {"title": "pandas で、1 日分の 24 時間の平年（推定）を読む", "lang": "python", "code":
                "import pandas as pd\n\n" + _UA + '\n'
                'url = "{data}/normals/hourly.parquet"\n'
                'h = pd.read_parquet(url, storage_options=ua)\n'
                'row = h[(h["station_code"] == {hourly_code}) & (h["month"] == 7) & (h["day"] == 1)]\n'
                'print(row.filter(like="h").T)'},
        ),
    },
    {
        "id": "amedas-10min", "title": "アメダス 10 分値・1 時間値", "page": "data/amedas/",
        "md": "data/amedas/index.md",
        "summary": "気象庁のサイトで約 9 日しか公開されない 10 分値を、半月ごとの NetCDF にしたもの。毎正時だけのファイルもある。",
        "update": "半月ごと（期間の終わりから 10 日ほど後に公開）",
        "source": "気象庁のアメダス 10 分値（bosai/amedas/data/map）",
        "processing": "形式の変換と半月ごとの集約。値は倍率つきの整数。",
        "citation": CITATION.format(what="アメダス 10 分値"),
        "columns": (),        # 変数の表は、実物の NetCDF から作る
        "notes": (
            "品質フラグ <変数>_q は、0 が正常です（日別値の _q とは意味が違います）。",
            "欠測は _FillValue（int16 は -32768）。netCDF4・xarray は自動でマスクします。",
            "地点の次元はアメダス番号（station_id）です。名前や位置は station/index.json にあります。",
            "収集が止まっていた期間は抜けています（index.json の missing_periods）。",
        ),
        "examples": (
            {"title": "半月のファイルをダウンロードして読む（東京 アメダス番号 44132）", "lang": "python", "code":
                'import urllib.request\nimport netCDF4\n\n'
                'req = urllib.request.Request("{data}/{amedas_path}",\n'
                '                             headers={{"User-Agent": "my-analysis"}})\n'
                'open("amedas.nc", "wb").write(urllib.request.urlopen(req).read())\n'
                'ds = netCDF4.Dataset("amedas.nc")\n'
                'i = list(ds["station_id"][:]).index("{amedas_no}")\n'
                't = netCDF4.num2date(ds["time"][-6:], ds["time"].units)\n'
                'for when, value in zip(t, ds["temp"][i, -6:]):\n'
                '    print(when, value)'},
        ),
    },
    {
        "id": "latest", "title": "いまの値（全地点）", "page": "data/", "md": "data/latest.md",
        "summary": "全地点の最新の気温・今日の最高最低・風・降水量・積雪を 1 つの JSON にしたもの。",
        "update": "10 分ごと（観測の 10〜20 分後）",
        "source": "気象庁のアメダス（10 分値）",
        "processing": "最新の 1 回分を抜き出し、10 倍の整数にした。",
        "citation": CITATION.format(what="アメダスの観測値"),
        "columns": LATEST_FIELDS,
        "notes": (
            "stations の鍵はアメダス番号です。値は配列で、順番は fields のとおりです。",
            "time が観測の時刻です。古いときは、収集か公開が止まっています。",
            "tnorm は当サイトが計算した推定で、気象庁の平年値ではありません。",
        ),
        "examples": (
            {"title": "東京のいまの気温を読む", "lang": "python", "code":
                'import json, urllib.request\n\n'
                'req = urllib.request.Request("{data}/amedas-latest.json",\n'
                '                             headers={{"User-Agent": "my-analysis"}})\n'
                'j = json.load(urllib.request.urlopen(req))\n'
                'row = dict(zip(j["fields"], j["stations"]["{amedas_no}"]))\n'
                'print(j["time"], row["name"], row["temp"] / 10 if row["temp"] is not None else None)'},
        ),
    },
    {
        "id": "stations", "title": "観測所の一覧", "page": "data/", "md": "data/stations.md",
        "summary": "観測所の番号（station_code・アメダス番号）の対応、名前、位置、どのデータがあるか。1 地点を 1 回で読める JSON もある。",
        "update": "毎日（観測所の情報と日別値が変わったとき）",
        "source": "気象庁のアメダス地点一覧と、当サイトの観測の記録",
        "processing": "番号の対応づけと集約。",
        "citation": CITATION.format(what="観測所の情報"),
        "columns": STATIONS_COLUMNS,
        "notes": (
            "名前が同じ地点があります。府県と番号で区別してください。",
            "1 地点の JSON（/data/station/{code}.json）は、大きい表を開けない道具や対話の AI 向けです。",
            "1 地点の JSON の記録は、当サイトが日別値から計算したもので、気象庁の公式の「観測史上」とは"
            "一致しないことがあります。",
        ),
        "examples": (
            {"title": "名前から番号を引く", "lang": "python", "code":
                'import json, urllib.request\n\n'
                'req = urllib.request.Request("{data}/stations.json",\n'
                '                             headers={{"User-Agent": "my-analysis"}})\n'
                'for s in json.load(urllib.request.urlopen(req))["stations"]:\n'
                '    if s["name"] == "東京":\n'
                '        print(s["station_code"], s["amedas"], s["pref"], s["first"], s["last"])'},
            {"title": "1 地点の JSON を読む", "lang": "python", "code":
                'import json, urllib.request\n\n'
                'req = urllib.request.Request("{data}/station/{code}.json",\n'
                '                             headers={{"User-Agent": "my-analysis"}})\n'
                'j = json.load(urllib.request.urlopen(req))\n'
                'print(j["name"], j["elements"]["tmax"])\n'
                'for r in j["records"]["tmax_highest"]["list"][:3]:\n'
                '    print(r["date"], r["value"])'},
        ),
    },
    {
        # 時別値は R2 にある（HOURLY_BASE）。項目ごとの年と地点数・大きさは、置いた files.json から数える（portal.py）。
        # files.json が一度も読めないサーバーでは、下の HOURLY_CSV で上書きする
        "id": "hourly", "title": "1 時間ごとの観測値", "page": "data/download/", "md": "data/hourly.md",
        "summary": "気象庁の 1 時間ごとの値。全国の月ごとの NetCDF と、地点ごとの全期間の NetCDF・Excel。項目と年は順に増やしている途中。",
        "update": "取り込みが進むたび",
        "source": "気象庁「過去の気象データ・ダウンロード」の時別値",
        "processing": "形式の変換と、月ごと・地点ごとの集約。",
        "citation": CITATION.format(what="時別の観測データ"),
        "columns": (),        # hourly_nc_columns()。ある項目だけ（portal.py）
        "task": ("ある地点の 1 時間ごとの値を見る → hourly の stations/{code}.nc（全期間）。ある時刻の全国は "
                 "months/{yyyy}-{mm}.nc（URL は「1 時間ごとの観測値」の項）。日本時間は time_jst。あるファイルは files.json"),
        "notes": (
            "どの地点・月のファイルがあるかは files.json を見てください。",
            "時刻は日本時間で、その時刻「まで」の値です。24 時は翌日の 0 時です。降水量と日照は前 1 時間の合計です。",
            "xarray は time を UTC に直して読みます。日本時間で選ぶときは time_jst を使ってください。",
            "気象庁の 1 日は 1 時から 24 時です。日ごとにまとめるときは、time_jst から 1 時間を引いた日付を使います。",
            "品質（_q）が 4 以下の値は統計に使わないでください。",
        ),
        "examples": (
            {"title": "xarray で、1 地点の全期間から日最高気温を作る", "lang": "python", "code":
                'import urllib.request\nimport numpy as np\nimport xarray as xr\n\n'
                '# このドメインは User-Agent の指定が要らない。丸ごと取ってから開く\n'
                'urllib.request.urlretrieve("{hourly_base}/stations/{h_station}.nc", "{h_station}-hourly.nc")\n'
                'ds = xr.open_dataset("{h_station}-hourly.nc").isel(station=0)\n'
                'day = (ds["time_jst"] - np.timedelta64(1, "h")).dt.floor("D")   # 1 日は 1 時から 24 時\n'
                't = ds["temp"].where(ds["temp_q"] >= 5)                        # 品質 5 以上だけ\n'
                'tmax = t.groupby(day.rename("date")).max()\n'
                '# 正時の値の最高なので、気象庁の日最高気温より低いことがある\n'
                'print(tmax.to_series().tail().round(1))'},
            {"title": "xarray で、ある時刻の気温が高い 5 地点を出す", "lang": "python", "code":
                'import urllib.request\nimport xarray as xr\n\n'
                'urllib.request.urlretrieve("{hourly_base}/months/{h_ym}.nc", "{h_ym}.nc")\n'
                'ds = xr.open_dataset("{h_ym}.nc")                              # 全地点 × 1 か月\n'
                'one = ds.swap_dims(time="time_jst").sel(time_jst="{h_ym}-15T14:00")   # 日本時間\n'
                't = one["temp"].where(one["temp_q"] >= 5)\n'
                'for i, v in t.to_series().nlargest(5).items():\n'
                '    print(ds["station_name"].values[i], round(float(v), 1))'},
        ),
    },
)

# files.json がまだ読めないときの「1 時間ごとの観測値」（地点 × 年の CSV。/data/custom/ の道具が読む物）
HOURLY_CSV = {
    "page": "data/custom/",
    "summary": "気象庁の 1 時間ごとの値（地点 × 年の CSV）。項目と年は順に増やしている途中で、まだ無い項目の列は空欄。",
    "processing": "形式の変換と、地点 × 年の分割。",
    "goal": "地点 × 年の CSV（{code}/{year}.csv.gz）",
    "task": ("ある地点の 1 時間ごとの気温を見る → hourly/{code}/{year}.csv.gz（URL は「1 時間ごとの観測値」の項）。"
             "年の範囲は index.json で確かめる"),
    "fetch_note": "1 時間ごとの値の .csv.gz は、gzip 圧縮の CSV（UTF-8）です。",
    "notes": (
        "どの地点・項目に何年の値があるかは index.json を見てください。",
        "time はその時刻「まで」です。降水量と日照は前 1 時間の合計です。",
        "値がないところは、CSV では空欄です。",
        "品質（_q）が 4 以下の値は統計に使わないでください。",
    ),
    "examples": (
        {"title": "pandas で 1 地点の 1 年を読む", "lang": "python", "code":
            'import pandas as pd\n\n'
            '# このドメインは User-Agent の指定が要らない\n'
            'df = pd.read_csv("{hourly_base}/{code}/{hourly_year}.csv.gz", parse_dates=["time"])\n'
            'print(df[["time", "temp", "temp_q"]].head())'},
    ),
}

# 時別の NetCDF の項目: (意味, 単位)。export_hourly_files.py の変数と合うことを試験する
HOURLY_NC_ELEMENTS = {
    "temp": ("気温", "℃"), "precip": ("前 1 時間の降水量", "mm"), "sun": ("前 1 時間の日照時間", "時間"),
    "wind_speed": ("風速（その時刻までの 10 分間の平均）", "m/s"), "wind_dir": ("風向（16 方位の番号と静穏。名前は flag_meanings）", ""),
    "humidity": ("相対湿度", "%"), "pressure": ("現地気圧", "hPa"),
}


def hourly_nc_columns(elements: list[str]) -> list[dict]:
    """時別の NetCDF の変数の表。elements は、ファイルにある項目。"""
    out = [
        _col("station_code", "地点番号（次元は station）", type_="int32", missing="なし"),
        _col("station_name", "地点の名前", type_="string", missing="なし"),
        _col("lat", "緯度", "度", "float32"), _col("lon", "経度", "度", "float32"), _col("alt", "標高", "m", "float32"),
        _col("time", "時刻（日本時間、時差 +09:00 つき。その時刻「まで」の値）", type_="int32", missing="なし"),
        _col("time_jst", "同じ時刻を日本時間のまま時差なしで書いた補助の座標。24 時は翌日の 00:00",
             type_="int32", missing="なし"),
    ]
    for eid in elements:
        if eid not in HOURLY_NC_ELEMENTS:
            continue
        meaning, unit = HOURLY_NC_ELEMENTS[eid]
        number = eid == "wind_dir"
        out.append(_col(eid, meaning, unit, "int16" if number else "int16（倍率 0.1）", "欠測値（_FillValue）"))
        out.append(_col(f"{eid}_q", f"{meaning.split('（')[0]}の品質（8 = 正常値、5 = 準正常値、4 以下は使わない）",
                        type_="int8", missing="欠測値（_FillValue）"))
        if eid == "temp":
            out.append(_col("temp_homog", "気温の均質番号（番号が違う期間は単純に比べられない）", type_="int8",
                            missing="欠測値（_FillValue）"))
    return out


def by_id(dataset_id: str) -> dict:
    return next(d for d in DATASETS if d["id"] == dataset_id)


def names(columns) -> list[str]:
    return [c["name"] for c in columns]
