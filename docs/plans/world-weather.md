# 世界の天気（time-j.net の都市ページ向け）を deb2 で動かす（設計）

2026-12-30。設計: Opus。実装: Sonnet。利用者の指示:「weather.time-j.net で公開する準備を進めて」。

time-j.net の都市ページは、ブラウザから `https://weather.time-j.net/data/world/` の JSON を読み、
空港の実測（METAR）と予報（ノルウェー気象局、met.no）を出す。取れなければ欄を隠す。
取得の道具 `fetch_world.py` はあるが、deb2 では一度も動いていない。動かす前に次を直す。

## W-1 パスは小文字

- サイトは URL を小文字にそろえていて、`generate.py` の `sweep_uppercase()` が大文字のファイルを消す。
  大文字の URL は 301 になり、その応答には CORS が付かないので、ブラウザから読めない。
- `metar/{icao}.json`・`forecast/{place}.json` を、`data/world/` の中から全部小文字で書く
  （例 `metar/rjtt.json`、`forecast/america/argentina/buenos_aires.json`）。
- 中身の `icao`・`place` と、`index.json` の一覧は、今の大文字まじりのまま。time-j.net 側は小文字で読むよう直してある。

## W-2 公開は generate.py が写す

- 今は `fetch_world.py` が `public/data/world/` を消してから写す。10 分ごとの生成と公開に重なると、欠けた状態が出る。
- `fetch_world.py` は `data/world/` だけに書く。**`public/` には触らない**（`--sync-only`・`--no-sync` は無くす）。
- `generate.py` が、毎回 `data/world/` を `public/data/world/` へ写す。中身が変わったものだけ書き、元に無いものは消す。
  `data/world/` が無ければ何もしない。失敗しても、サイトのほかの部分は止めない。
  生成と公開は `public.lock` で直列なので、公開の途中で変わらない。`--clean` の後も自動で戻る。
- `sweep_uppercase()` に消されないことを試験する。
- ファイルは、別の名前に書いてから名前を替える。中身が同じなら触らない。

## W-3 met.no の決まりに沿う（https://api.met.no/doc/TermsOfService）

- 応答の `Expires` まで同じ問い合わせをしない。`Last-Modified` をそのまま `If-Modified-Since` に付ける。304 なら中身はそのまま。
- 都市ごとの控え（`Last-Modified`・`Expires`・最後に確かめた時刻）は `data/world_state.json`（公開しない場所）。
- **通信は時間でならす。** 1 回にまとめて 515 都市を取らず、毎時の回で、最後に確かめてから 5 時間以上たった都市を
  古い順に、1 回 110 都市まで取る。全部の都市が、およそ 5 時間ごとに新しくなる。
  まだ 1 度も取っていない都市があるときだけ、上限なしで取る（初回。0.3 秒間隔で 4 分ほど）。
- 間隔は 0.3 秒以上のまま。緯度経度は小数 4 桁まで。User-Agent は今のまま。
- 403 と 429 が返ったら、その回の予報はすぐやめる（取り直さない）。次の回にまた試す。

## W-4 1 つの失敗で止めない

- METAR を先に取り、予報と分ける。片方が失敗しても、もう片方は進める。
- 1 都市が失敗（時間切れ・5xx・中身がおかしい）したら、前の値を残して次へ。続けて 5 都市失敗したら、その回の予報はやめる。
- `index.json` は、その回に取れた分だけでなく、**ファイルがある物の全部**を並べる。`forecast_updated`・`metar_updated` は、
  その種類が 1 つでも取れた回の時刻。
- 都市マスターから無くなった都市と局のファイルは消す（マスターが読めないか空なら、何も消さずに止まる）。
- 途中で止められても、取れた分の控えが残る。二重に動かない（取れなければ、すぐ終わるロック）。
- 終わりの 1 行に、METAR の局数、予報の新しい・変わらない・失敗の数、かかった秒数。全部失敗したときだけ終了コード 1。

## W-5 出さないもの

- 日本の予報は出さない（`forecast=false`。気象業務法の線引き）。この決まりが守られることを試験する。
- データの一覧（catalog.json・llms.txt・ダウンロードのページ）には載せない。time-j.net のための中継ぎなので。

## cron（deb2。足すのは本人）

```cron
# 世界の天気（time-j.net の都市ページ用）。METAR は毎時、予報は都市ごとに約 5 時間おき
13 * * * * cd $HOME/dev/weather/WeatherStatic && ../.venv/bin/python fetch_world.py >> $HOME/dev/weather/logs/world.log 2>&1
```

13 分にするのは、毎正時の通報が出そろったあとで、18 分の生成と公開に間に合うため。met.no が避けてほしいという、
正時ちょうどの集中も避けられる。前の案（毎時 40 分に全都市）はやめる。

## 確かめ方

- 手元に置いた偽のサーバーで: 小文字のパス、304、`Expires` の前は聞かない、403・429 でやめる、1 都市の失敗、
  続けて 5 都市の失敗、METAR だけ失敗、2 回目に変わらないファイルを触らない、110 都市の上限と古い順、二重起動。
- 本物には、METAR 1 回と予報 3 都市だけ。形が time-j.net の読む形（`DATA_CONTRACT.md` の world の節）と合うこと。
- ファイルは約 900 個増えて約 17,500 個。Pages の上限は 20,000。
