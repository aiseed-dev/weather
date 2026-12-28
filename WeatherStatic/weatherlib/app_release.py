"""いちばん新しい Windows 版（GitHub Release）を、サイトの生成のたびに引く。

/app/ のダウンロードのボタンに、版と大きさを入れるため。版を上げるたびに手で書き換えずに済む
（リリースは git のタグを打って push するだけ。docs/windows-app.md）。

- 引き先: https://api.github.com/repos/aiseed-dev/weather/releases（認証なし。公開の情報を読むだけ）
- タグが app-v で始まり、AIseed-Weather-windows-*.zip の資産を持つ、下書きでないリリースのうち、
  公開がいちばん新しいもの。試験版（prerelease）も含める
- 結果は ~/.cache/weather-site/app_release.json に 1 時間置く。生成は毎時と 10 分ごとに走り、
  認証なしの上限は 1 時間に 60 回なので、叩きすぎない
- 取れなかったら置いてある古い結果を使い、それも無ければ None。例外は外に出さない
"""
from __future__ import annotations

import fnmatch
import json
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

API = "https://api.github.com/repos/aiseed-dev/weather/releases?per_page=10"
RELEASES_URL = "https://github.com/aiseed-dev/weather/releases"
USER_AGENT = "weather.time-j.net site generator"
CACHE = Path.home() / ".cache" / "weather-site" / "app_release.json"
CACHE_SECONDS = 3600
_TAG_PREFIX = "app-v"
_ASSET = "AIseed-Weather-windows-*.zip"


def _fetch(url: str) -> list:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=15) as res:
        return json.load(res)


def pick_latest(releases: list) -> dict | None:
    """GitHub の応答から、使うリリースを 1 つ選ぶ（なければ None）。"""
    best = None
    for r in releases:
        tag = str(r.get("tag_name", ""))
        if r.get("draft") or not tag.startswith(_TAG_PREFIX):
            continue
        zips = [a for a in r.get("assets", []) if fnmatch.fnmatch(str(a.get("name", "")), _ASSET)]
        if not zips:
            continue
        published = str(r.get("published_at") or "")
        if best is None or published > best[0]:
            best = (published, r, zips[0])
    if best is None:
        return None
    published, r, zip_asset = best
    return {
        "version": str(r["tag_name"])[len(_TAG_PREFIX):],
        "zip_url": zip_asset["browser_download_url"],
        "page_url": r["html_url"],
        "size_mb": round(int(zip_asset.get("size", 0)) / 1024 / 1024),
        "published": published[:10],
        "prerelease": bool(r.get("prerelease")),
    }


def _read_cache(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and "fetched_at" in data else None
    except (OSError, ValueError):
        return None


def latest_windows_release(
    *,
    fetch: Callable[[str], list] = _fetch,
    cache_path: Path = CACHE,
    now: Callable[[], float] = time.time,
) -> dict | None:
    """{"version": "0.1.1", "zip_url", "page_url", "size_mb": 209, "published": "2026-10-18",
    "prerelease": True} か None。"""
    cached = _read_cache(cache_path)
    if cached and 0 <= now() - cached["fetched_at"] < CACHE_SECONDS:
        return cached.get("release")
    try:
        release = pick_latest(fetch(API))
    except Exception as exc:
        print(f"  [app_release] GitHub から引けませんでした（{type(exc).__name__}: {exc}）。"
              + ("置いてある古い結果を使います" if cached else "ボタンは一般のリンクにします"))
        return cached.get("release") if cached else None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"fetched_at": now(), "release": release}, ensure_ascii=False),
            encoding="utf-8")
    except OSError:
        pass
    return release
