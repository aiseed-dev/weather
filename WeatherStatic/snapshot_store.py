#!/usr/bin/env python3
"""観測ストアの控え用の写しを hikae/ に作る。

設計は docs/plans/store-snapshot.md、戻し方は docs/operations.md の「バックアップ」。

控えの機械は毎晩 3 時に deb2 を読むだけで写す。store/ をそのまま写させると、
weather.sqlite の本体と -wal が別々の瞬間になったり、observations.nc と
ingest_log がずれたりする（ingest_log が nc より新しい状態で戻すと、その回は
二度と取り直されない）。そこで、書込ジョブと同じロックを取り、同じ瞬間の 2 つを
写しておく。

**前の良い写しを壊さないことを最優先にする。** 2 つとも .tmp に写して確かめ、
両方そろってから名前を替える。途中でどこかが失敗したら、前の写しに手を付けず
終了コード 1 で終わる。

2 回の rename はまとめては不可分にならない。その間で止まった場合は
SNAPSHOT.json の sha256 と合わなくなるので、読む側は `--check` で見分けられる。

使い方:
    python snapshot_store.py           # 写しを作る
    python snapshot_store.py --check [DIR]   # 写しが SNAPSHOT.json と合うか確かめる
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import netCDF4 as nc

from weatherlib.storelock import store_lock

BASE = Path(__file__).resolve().parent
STORE = BASE / "store"
HIKAE = BASE / "hikae"
# 写しの道具どうしが重ならないためのロック（手で打った回と cron の回）。
# 重なると同じ .tmp を奪い合う。hikae/ の中に置くと控えに混ざるので外に置く。
SELF_LOCK = BASE / "hikae.lock"
# 書込ジョブを待つ上限。3 時の控えに間に合わない写しを作っても仕方がない
LOCK_TIMEOUT = 600.0

NC_NAME = "observations.nc"
DB_NAME = "weather.sqlite"
JSON_NAME = "SNAPSHOT.json"
# SQLite が本体の脇に作るファイル。古いものが新しい本体の隣に残っていると、
# 開いたときに混ぜられて壊れる
SIDE = ("-wal", "-shm", "-journal")
JST = timezone(timedelta(hours=9))


def log(msg: str) -> None:
    print(f"{datetime.now(JST):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def sha256_of(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fsync(path: Path) -> None:
    """名前を替える前に中身をディスクへ出す。

    出さずに替えると、電源断で「名前は新しいが中身が空」になりうる。
    ディスク満杯がここで初めてエラーになることもある。
    """
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def remove_tmp(hikae: Path) -> None:
    """書きかけを消す。残すと容量を食い、収集の側をディスク満杯にしかねない。"""
    for name in (DB_NAME, NC_NAME, JSON_NAME):
        for suffix in ("", *SIDE):
            (hikae / f"{name}.tmp{suffix}").unlink(missing_ok=True)


def copy_sqlite(src: Path, dst: Path) -> None:
    # mode=rw は「無ければ作らない」ため。素の connect だと、src が無いときに
    # 空のデータベースができて、それを良い写しとして残してしまう。
    # ro でないのは、落ちた書込ジョブが残した -wal を回復できるようにするため。
    with closing(sqlite3.connect(f"{src.resolve().as_uri()}?mode=rw", uri=True)) as s, \
         closing(sqlite3.connect(dst)) as d:
        s.backup(d)
        # 写しは 1 ファイルで完結させる（WAL の印を引き継ぐと、開くたびに脇の
        # ファイルができる）。戻したあとは open_store が WAL に戻す
        d.execute("PRAGMA journal_mode=DELETE")


def check_sqlite(path: Path) -> str | None:
    """整合性を確かめて ingest_log の最新の fetched_at を返す。駄目なら例外。"""
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        result = [r[0] for r in conn.execute("PRAGMA integrity_check")]
        if result != ["ok"]:
            raise RuntimeError(f"weather.sqlite の integrity_check が失敗: {result[:3]}")
        # 中身の無いデータベースも integrity_check は通るので、表があることも見る
        conn.execute("SELECT COUNT(*) FROM stations").fetchone()
        return conn.execute("SELECT MAX(fetched_at) FROM ingest_log").fetchone()[0]


def check_nc(path: Path) -> None:
    """写した nc が開けることを確かめる。

    元が壊れている（途中で切れている等）ときに、前の良い写しを上書きしないため。
    値は読まない（列読みは libnetcdf の実寸越え読みがある。ncstore.py を参照）。
    """
    with nc.Dataset(path, "r") as ds:
        if "station_id" not in ds.variables:
            raise RuntimeError("observations.nc に station_id が無い")


def snapshot() -> str:
    """写しを 1 回作り、記録に残す 1 行を返す。失敗は例外。"""
    started = time.monotonic()
    src_db, src_nc = STORE / DB_NAME, STORE / NC_NAME
    tmp_db, tmp_nc = HIKAE / f"{DB_NAME}.tmp", HIKAE / f"{NC_NAME}.tmp"

    try:
        # ロックを持つのは写す間だけ。検査と sha256 は放してから行う
        with store_lock(LOCK_TIMEOUT, log=log):
            for p in (src_db, src_nc):
                if not p.is_file():
                    raise FileNotFoundError(f"写す元がありません: {p}")
            HIKAE.mkdir(parents=True, exist_ok=True)
            remove_tmp(HIKAE)          # 前に途中で止まった回の書きかけ
            taken = datetime.now(timezone.utc)
            copy_sqlite(src_db, tmp_db)
            shutil.copy2(src_nc, tmp_nc)

        latest = check_sqlite(tmp_db)
        check_nc(tmp_nc)
        meta = {
            "taken_at_utc": taken.isoformat(timespec="seconds"),
            "taken_at_jst": taken.astimezone(JST).isoformat(timespec="seconds"),
            "files": {name: {"size": tmp.stat().st_size, "sha256": sha256_of(tmp)}
                      for name, tmp in ((DB_NAME, tmp_db), (NC_NAME, tmp_nc))},
            "latest_fetched_at": latest,
        }
        tmp_json = HIKAE / f"{JSON_NAME}.tmp"
        tmp_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
        for p in (tmp_db, tmp_nc, tmp_json):
            fsync(p)

        # ここまで全部うまくいったので、前の写しを置き換える。
        # SNAPSHOT.json は最後。途中で止まれば古い sha256 と合わなくなる
        for suffix in SIDE:
            (HIKAE / f"{DB_NAME}{suffix}").unlink(missing_ok=True)
        tmp_db.replace(HIKAE / DB_NAME)
        tmp_nc.replace(HIKAE / NC_NAME)
        tmp_json.replace(HIKAE / JSON_NAME)
        fsync(HIKAE)
    finally:
        if HIKAE.is_dir():
            remove_tmp(HIKAE)

    sizes = " ".join(f"{n} {f['size'] / 1e6:.1f}MB" for n, f in meta["files"].items())
    return f"写しました: {sizes}（{time.monotonic() - started:.1f} 秒）"


def check(directory: Path) -> int:
    """2 つのファイルが SNAPSHOT.json と同じ回のものかを確かめる（戻す前に使う）。"""
    try:
        meta = json.loads((directory / JSON_NAME).read_text(encoding="utf-8"))
        bad = [name for name in (DB_NAME, NC_NAME)
               if sha256_of(directory / name) != meta["files"][name]["sha256"]]
    except (OSError, ValueError, KeyError) as exc:
        log(f"✗ 確かめられません: {exc}")
        return 1
    if bad:
        log(f"✗ SNAPSHOT.json と合いません: {', '.join(bad)}（途中で止まった写し。"
            "控えの前の世代を使う）")
        return 1
    log(f"✓ そろっています（{meta['taken_at_jst']} の写し）")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", nargs="?", const=HIKAE, type=Path, metavar="DIR",
                    help="写さず、写しが SNAPSHOT.json と合うかを確かめる")
    args = ap.parse_args(argv)
    if args.check is not None:
        return check(args.check)
    try:
        # 別の回が動いていれば待たずにやめる（任せればよい）
        with store_lock(0, path=SELF_LOCK):
            log(snapshot())
    except Exception as exc:
        log(f"✗ 写せませんでした: {type(exc).__name__}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
