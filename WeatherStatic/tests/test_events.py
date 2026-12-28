#!/usr/bin/env python3
"""お知らせの催し（weatherlib/events.py）。hide_after を過ぎたものは消える。

確かめること
  1. hide_after の前は出る・後は消える（タイムゾーン付きで比べる）
  2. 複数あれば、過ぎたものだけが消える。無ければ空
  3. now がタイムゾーン無しなら、取り違えを防ぐため断る
  4. hide_after にタイムゾーンが無ければ、日本時間として読む
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from weatherlib import events  # noqa: E402

JST = timezone(timedelta(hours=9))
EV = {"title": "勉強会", "hide_after": "2026-10-26T00:00:00+09:00"}


def main() -> int:
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  {'OK' if cond else 'NG'} {name}")
        ok &= bool(cond)

    print("1. hide_after の前と後")
    check("前日の夜は出る", events.active_events([EV], datetime(2026, 10, 25, 23, 59, tzinfo=JST)) == [EV])
    check("hide_after の瞬間から消える", events.active_events([EV], datetime(2026, 10, 26, 0, 0, tzinfo=JST)) == [])
    check("後は消える", events.active_events([EV], datetime(2026, 11, 1, tzinfo=JST)) == [])
    check("別のタイムゾーン（UTC）の now でも同じ瞬間で比べる",
          events.active_events([EV], datetime(2026, 10, 25, 14, 59, tzinfo=timezone.utc)) == [EV]
          and events.active_events([EV], datetime(2026, 10, 25, 15, 0, tzinfo=timezone.utc)) == [])

    print("2. 複数・空")
    old = {"title": "終わった", "hide_after": "2026-10-01T00:00:00+09:00"}
    check("過ぎたものだけが消える", events.active_events([old, EV], datetime(2026, 10, 20, tzinfo=JST)) == [EV])
    check("空の一覧は空", events.active_events([], datetime(2026, 10, 20, tzinfo=JST)) == [])

    print("3. タイムゾーン無しの now")
    try:
        events.active_events([EV], datetime(2026, 10, 20))
        check("断る", False)
    except ValueError:
        check("断る", True)

    print("4. hide_after のタイムゾーン無し")
    naive = {"title": "x", "hide_after": "2026-10-26T00:00:00"}
    check("日本時間の 10/26 0 時として読む（UTC の 10/25 14:59 はまだ出る）",
          events.active_events([naive], datetime(2026, 10, 25, 14, 59, tzinfo=timezone.utc)) == [naive]
          and events.active_events([naive], datetime(2026, 10, 25, 15, 0, tzinfo=timezone.utc)) == [])

    print("✓ ok" if ok else "✗ 催しの絞り込みが壊れています")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
