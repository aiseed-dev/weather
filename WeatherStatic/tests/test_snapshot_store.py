#!/usr/bin/env python3
"""snapshot_store.py（観測ストアの控え用の写し）を確かめる。

この写しは、作り直せない観測値を別の機械へ移す唯一のそろった道。
一番まずいのは「黙って壊れた写し」と「前の良い写しを消すこと」なので、
失敗の場合ごとに、前の写しがそのまま残ることを見る。
"""
import json
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from unittest import mock

WS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WS))
import os  # noqa: E402

import snapshot_store as snap  # noqa: E402
from weatherlib.ncstore import NcStore  # noqa: E402
from weatherlib.store import open_store  # noqa: E402
from weatherlib.storelock import store_lock  # noqa: E402

results: list[bool] = []


def expect(name: str, good: bool) -> None:
    print(f"  {'OK' if good else 'NG'} {name}")
    results.append(bool(good))


def build_store(store: Path) -> None:
    conn = open_store(store / "weather.sqlite")
    ncs = NcStore(store / "observations.nc", conn)
    ncs.write_hour(datetime(2026, 10, 5, 1), {"11001": {"temp": 155}, "11016": {"temp": 160}})
    conn.execute("INSERT INTO ingest_log VALUES ('map_hour', '2026-10-05T01:00', "
                 "'2026-10-05T01:30:00+09:00')")
    conn.commit()
    ncs.close()
    conn.close()


def rows(db: Path) -> dict[str, list]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
                for t in ("stations", "amedas_log", "ingest_log")}
    finally:
        conn.close()


def contents(d: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in d.iterdir()} if d.exists() else {}


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        snap.STORE = root / "store"
        snap.HIKAE = root / "hikae"
        snap.SELF_LOCK = root / "hikae.lock"
        os.environ["WEATHER_STORE_LOCK"] = str(root / "store.lock")
        build_store(snap.STORE)
        db, ncf = snap.HIKAE / "weather.sqlite", snap.HIKAE / "observations.nc"
        names = {"weather.sqlite", "observations.nc", "SNAPSHOT.json"}

        print("1. ロックが取れないときは何も書かない")
        snap.LOCK_TIMEOUT = 0
        with store_lock():
            expect("終了コード 1", snap.main([]) == 1)
        expect("hikae/ を作らない", not snap.HIKAE.exists())

        print("2. 写しが元と同じ中身になる")
        expect("終了コード 0", snap.main([]) == 0)
        expect("3 つのファイルだけができる", set(contents(snap.HIKAE)) == names)
        expect("nc が同じ", ncf.read_bytes() == (snap.STORE / "observations.nc").read_bytes())
        expect("sqlite の行と ingest_log が同じ", rows(db) == rows(snap.STORE / "weather.sqlite"))
        meta = json.loads((snap.HIKAE / "SNAPSHOT.json").read_text(encoding="utf-8"))
        expect("latest_fetched_at", meta["latest_fetched_at"] == "2026-10-05T01:30:00+09:00")
        expect("大きさと sha256", all(
            f["size"] == (snap.HIKAE / n).stat().st_size
            and f["sha256"] == snap.sha256_of(snap.HIKAE / n)
            for n, f in meta["files"].items()))
        expect("--check が通る", snap.main(["--check", str(snap.HIKAE)]) == 0)

        print("3. WAL にしか無い行も写る")
        writer = open_store(snap.STORE / "weather.sqlite")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO ingest_log VALUES ('map_hour', '2026-10-05T02:00', "
                       "'2026-10-05T02:30:00+09:00')")
        writer.commit()
        wal = snap.STORE / "weather.sqlite-wal"
        expect("前提: -wal に書きかけがある", wal.exists() and wal.stat().st_size > 0)
        # 書いた側が開いたままでも、本体には行が無い状態で写す
        expect("終了コード 0", snap.main([]) == 0)
        writer.close()
        expect("写しにその行がある",
               any(r[1] == "2026-10-05T02:00" for r in rows(db)["ingest_log"]))

        good = contents(snap.HIKAE)

        def unchanged(label: str, rc: int) -> None:
            expect(f"{label}: 終了コード 1", rc == 1)
            expect(f"{label}: 前の写しがそのまま・.tmp も残らない", contents(snap.HIKAE) == good)

        print("4. 失敗しても前の良い写しを消さない")
        # 写した物の integrity_check が通らない（索引と表の食い違いを作る）
        broken = root / "broken"
        shutil.copytree(snap.STORE, broken)
        conn = sqlite3.connect(broken / "weather.sqlite")
        conn.executescript("CREATE TABLE x (a); CREATE INDEX xi ON x(a);"
                           "INSERT INTO x VALUES (1);")
        conn.execute("PRAGMA writable_schema=ON")
        conn.execute("UPDATE sqlite_master SET rootpage = "
                     "(SELECT rootpage FROM sqlite_master WHERE name='x') WHERE name='xi'")
        conn.commit()
        conn.close()
        real_store, snap.STORE = snap.STORE, broken
        # backup はページを写すだけで通るので、止めるのは写した側の検査
        with mock.patch.object(snap, "check_sqlite", wraps=snap.check_sqlite) as checked:
            rc = snap.main([])
        expect("壊れた sqlite: 写した物の検査まで進んで止まる", checked.called)
        unchanged("壊れた sqlite", rc)

        shutil.copy2(real_store / "weather.sqlite", broken / "weather.sqlite")
        (broken / "observations.nc").write_bytes(
            (real_store / "observations.nc").read_bytes()[:1000])
        unchanged("途中で切れた nc", snap.main([]))

        (broken / "observations.nc").unlink()
        unchanged("元の nc が無い", snap.main([]))

        shutil.copy2(real_store / "observations.nc", broken / "observations.nc")
        (broken / "weather.sqlite").unlink()
        unchanged("元の sqlite が無い", snap.main([]))
        expect("無い sqlite を空で作らない", not (broken / "weather.sqlite").exists())
        snap.STORE = real_store

        def disk_full(src, dst, **kw):
            Path(dst).write_bytes(b"half")
            raise OSError(28, "No space left on device")

        with mock.patch.object(snap.shutil, "copy2", disk_full):
            unchanged("ディスク満杯", snap.main([]))

        with store_lock():
            unchanged("書込ジョブがロック中", snap.main([]))
        with store_lock(path=snap.SELF_LOCK):
            unchanged("写しが二重に起動", snap.main([]))

        print("5. 途中で止まった回の後始末と見分け")
        for n in ("weather.sqlite.tmp", "observations.nc.tmp", "weather.sqlite-wal"):
            (snap.HIKAE / n).write_bytes(b"leftover")
        # 2 回の rename の間で落ちた状態: sqlite だけ新しい
        real_replace = Path.replace

        def die_on_nc(self, target):
            if self.name == "observations.nc.tmp":
                raise OSError("ここで落ちた")
            return real_replace(self, target)

        conn = open_store(snap.STORE / "weather.sqlite")
        conn.execute("INSERT INTO ingest_log VALUES ('map_hour', '2026-10-05T03:00', "
                     "'2026-10-05T03:30:00+09:00')")
        conn.commit()
        conn.close()
        with mock.patch.object(Path, "replace", die_on_nc):
            expect("終了コード 1", snap.main([]) == 1)
        expect("--check が食い違いを見つける", snap.main(["--check", str(snap.HIKAE)]) == 1)
        expect("次の回で直る", snap.main([]) == 0 and snap.main(["--check", str(snap.HIKAE)]) == 0)
        expect("書きかけと古い -wal が消える", set(contents(snap.HIKAE)) == names)
        expect("ロックは放されている", _lock_free())

    ok = all(results)
    print("✓ ok" if ok else "✗ 控えの写しが壊れています")
    return 0 if ok else 1


def _lock_free() -> bool:
    try:
        with store_lock(0):
            return True
    except TimeoutError:
        return False


if __name__ == "__main__":
    sys.exit(main())
