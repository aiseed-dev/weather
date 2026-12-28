"""お知らせの催し（勉強会など）。日が過ぎたものは、次の生成で消える。

催しの一覧は generate.py の EVENTS。1 件足すだけで、トップと /app/・/app/forecast/・/gfs-guide/ に出る。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))


def active_events(events: list[dict], now: datetime) -> list[dict]:
    """hide_after を過ぎていない催しだけ。比べるのはタイムゾーン付きの時刻どうし。

    now はタイムゾーン付きで渡す（無ければ断る）。hide_after にタイムゾーンが無いときは、
    サーバーの時計に左右されないよう、日本時間として読む。"""
    if now.tzinfo is None:
        raise ValueError("now はタイムゾーン付きにしてください")
    out = []
    for event in events:
        end = datetime.fromisoformat(event["hide_after"])
        if end.tzinfo is None:
            end = end.replace(tzinfo=JST)
        if now < end:
            out.append(event)
    return out
