# 観測ストアの控え用の写し（hikae/）（設計）

2026-12-07。設計: Opus（Weather アプリ開発）、実装: Sonnet（Weather アプリ実装）。

## 経緯

- 「aiaiの管理者」が、毎晩 3 時に、控えの機械から deb2 を読むだけで写す仕組みを作っている
  （rsnapshot。deb2 の鍵は `rrsync -ro /` で、deb2 では何も動かせない）。
- weather の作り直せない物の中心は `WeatherStatic/store/`。中身は `observations.nc` と `weather.sqlite`。
  - `observations.nc` は、写してから名前を替える方式で書く（`store.lock` で直列化）。
  - `weather.sqlite` は、WAL でその場に書く（`weatherlib/store.py`）。
    - 収集中に本体と `-wal` を別々に写すと、壊れたり、直近の書き込みが抜けたりする。
  - 2 つのずれも困る。
    - `ingest_log` が nc より新しい状態で戻すと、その回は「取り込み済み」のまま、二度と取り直されない。
    - `stations.row` は nc の行と対応している。
- そこで、weather の側で 3 時より前に、ロックを取って、そろった写しを `WeatherStatic/hikae/` に作る。
  控えの機械は、`store/` の代わりにこれを写す。
- `data/`・`master/`・`public_amedas/` の書き込みは、どれも写してから名前を替える方式なので、
  控えの機械がそのまま写してよい（`fetch_amedas_mirror.py`・`weatherlib/pointdaily.py` で確認）。

## 道具 `WeatherStatic/snapshot_store.py`

1. `weatherlib/storelock.py` の既定のロック（`WeatherStatic/store.lock`）を取る。
   - 他の書込ジョブと同じやり方にする。
   - 待つのは最長 10 分。取れなければ、終了コード 1 で止まり、何も書かない。
2. `weather.sqlite` を、Python の `sqlite3` の `Connection.backup()` で
   `hikae/weather.sqlite.tmp` に写す。
   - 写した物に `PRAGMA integrity_check` を掛け、`ok` でなければ止まる。
   - 通れば `hikae/weather.sqlite` へ名前を替える。
3. `observations.nc` を `hikae/observations.nc.tmp` に写し（`shutil.copy2`）、
   `hikae/observations.nc` へ名前を替える。
   - 読む側（libnetcdf）の気になる癖（memory の「実寸越え読み」）は、ファイルを丸ごと写すので関係しない。
4. ロックを放す。
5. `hikae/SNAPSHOT.json` を書く（写してから名前を替える）。中身は次のとおり。
   - 写した時刻（UTC と JST）
   - 2 つのファイルの大きさと sha256
   - `ingest_log` の最新の `fetched_at`
   - 戻すときに、どの時点の写しかが分かるようにするため。
6. 表示は 1 行（時刻・大きさ・かかった秒）。cron の記録（logs/）に残る。

- ロックを持つ時間は短くする（写す間だけ）。sha256 の計算は、ロックを放してから行う。
- `hikae/` は `.gitignore` に入れる。
- 古い世代は残さない（毎回上書き）。世代は控えの機械（rsnapshot）が持つ。

## 戻し方（docs/operations.md の「バックアップ」の節に書く）

1. deb2 の cron の収集の行を止める（本人の操作）。
2. 控えから `hikae/observations.nc` と `hikae/weather.sqlite` を `store/` へ置く。
   - `store/` の `-wal`・`-shm` は消す。
3. `SNAPSHOT.json` の時刻より後の分は、次の手で取り戻す。
   - 日別: `backfill_etrn.py`
   - 10 分値: 気象庁に残っている間なら、ミラーの取得で戻る。
4. cron を戻す。

## cron（本人が足す。deb2 の crontab は本人の台帳）

```
40 2 * * * cd $HOME/dev/weather/WeatherStatic && ../.venv/bin/python snapshot_store.py >> $HOME/dev/weather/logs/snapshot.log 2>&1
```

- 2 時 40 分は、3 時の控えの前に終わり、毎時 52 分の公開とも重ならない時刻。
- logs/ は logrotate の対象なので、記録は自動で回る（`*.log`）。

## 試験 `WeatherStatic/tests/test_snapshot_store.py`

- 作り物の store（make_testdata の流儀）で写し、2 つのファイルが元と同じ中身になること。
  - sqlite は、表の行数と `ingest_log` で確かめる。
- WAL に書きかけの行がある状態でも、backup で写した物に、その行が入っていること。
- ロックが取れないときは、終了コード 1 で、`hikae/` に何も書かないこと。
- `integrity_check` が通らないときは、名前を替えずに止まること（壊れた写しで前の良い写しを消さない）。

## 終わったあと

- 「aiaiの管理者」に、hikae/ の道と、cron が動き始めた日を知らせる（Opus が行う）。
  控えの対象を `store/` から `hikae/` に替えてもらうため。
- コミットと push は、本人の指示があってから。deb2 への pull と cron の行は、本人の操作。
