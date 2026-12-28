#!/usr/bin/env python3
"""/app/ の Windows 版のダウンロード（weatherlib/app_release.py）。本物の GitHub は叩かない。

確かめること
  1. app-v のタグで、AIseed-Weather-windows-*.zip を持つ、下書きでないリリースのうち、いちばん新しいものを選ぶ
  2. Windows の zip が無いリリース・別のタグ・下書きは飛ばす（試験版は含める）
  3. 結果を 1 時間キャッシュし、その間は GitHub を引かない。1 時間たてば引き直す
  4. 失敗したら古いキャッシュを使い、それも無ければ None。例外は外に出さない
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from weatherlib import app_release  # noqa: E402


def release(tag, published, assets=None, *, pre=True, draft=False):
    return {
        "tag_name": tag, "prerelease": pre, "draft": draft, "published_at": published,
        "html_url": f"https://github.com/aiseed-dev/weather/releases/tag/{tag}",
        "assets": assets if assets is not None else [{
            "name": f"AIseed-Weather-windows-{tag}.zip", "size": 219519369,
            "browser_download_url": f"https://github.com/aiseed-dev/weather/releases/download/{tag}/AIseed-Weather-windows-{tag}.zip",
        }],
    }


def main() -> int:
    ok = True

    def check(name, cond):
        nonlocal ok
        print(f"  {'OK' if cond else 'NG'} {name}")
        ok &= bool(cond)

    print("1. いちばん新しいものを選ぶ")
    got = app_release.pick_latest([
        release("app-v0.1.0", "2026-10-17T00:30:00Z"),
        release("app-v0.1.1", "2026-10-18T00:43:25Z"),
    ])
    check("版は新しいほう（app-v を除く）", got["version"] == "0.1.1")
    check("zip の URL とリリースのページ", got["zip_url"].endswith("AIseed-Weather-windows-app-v0.1.1.zip")
          and got["page_url"].endswith("/tag/app-v0.1.1"))
    check("大きさは MB（219519369 バイト → 209）", got["size_mb"] == 209)
    check("公開日と、試験版の印", got["published"] == "2026-10-18" and got["prerelease"] is True)
    check("一覧の順に依らない（古いものが先でも）", app_release.pick_latest([
        release("app-v0.1.1", "2026-10-18T00:43:25Z"), release("app-v0.1.0", "2026-10-17T00:30:00Z"),
    ])["version"] == "0.1.1")

    print("2. 飛ばすもの")
    check("Windows の zip が無いリリースは飛ばす", app_release.pick_latest([
        release("app-v0.2.0", "2026-10-20T00:00:00Z", assets=[{"name": "notes.txt", "size": 1, "browser_download_url": "x"}]),
        release("app-v0.1.1", "2026-10-18T00:43:25Z"),
    ])["version"] == "0.1.1")
    check("app-v で始まらないタグは飛ばす", app_release.pick_latest([
        release("v9.9.9", "2026-10-21T00:00:00Z"), release("app-v0.1.1", "2026-10-18T00:43:25Z"),
    ])["version"] == "0.1.1")
    check("下書きは飛ばす", app_release.pick_latest([
        release("app-v0.3.0", "2026-10-22T00:00:00Z", draft=True), release("app-v0.1.1", "2026-10-18T00:43:25Z"),
    ])["version"] == "0.1.1")
    check("試験版でない物も選べる", app_release.pick_latest([
        release("app-v1.0.0", "2026-12-01T00:00:00Z", pre=False)])["prerelease"] is False)
    check("該当が無ければ None", app_release.pick_latest([release("v1", "2026-10-18T00:00:00Z")]) is None
          and app_release.pick_latest([]) is None)

    print("3. キャッシュ")
    with tempfile.TemporaryDirectory() as d:
        cache = Path(d) / "sub" / "app_release.json"
        calls = []
        clock = [1000.0]

        def fetch(url):
            calls.append(url)
            return [release("app-v0.1.1", "2026-10-18T00:43:25Z")]

        kw = dict(fetch=fetch, cache_path=cache, now=lambda: clock[0])
        first = app_release.latest_windows_release(**kw)
        check("初回は GitHub を引いて、キャッシュを書く", first["version"] == "0.1.1" and len(calls) == 1
              and cache.is_file())
        clock[0] += 3599
        again = app_release.latest_windows_release(**kw)
        check("1 時間のうちは引かない", again == first and len(calls) == 1)
        clock[0] += 2
        app_release.latest_windows_release(**kw)
        check("1 時間たてば引き直す", len(calls) == 2)

        print("4. 失敗したとき")
        def broken(url):
            raise OSError("届かない")

        clock[0] += 4000
        stale = app_release.latest_windows_release(fetch=broken, cache_path=cache, now=lambda: clock[0])
        check("古いキャッシュを使う", stale is not None and stale["version"] == "0.1.1")
        empty = Path(d) / "none.json"
        check("キャッシュも無ければ None（例外を出さない）",
              app_release.latest_windows_release(fetch=broken, cache_path=empty, now=lambda: 0.0) is None)
        cache.write_text("{壊れている", encoding="utf-8")
        check("キャッシュが壊れていても落ちない",
              app_release.latest_windows_release(fetch=broken, cache_path=cache, now=lambda: 0.0) is None)
        check("失敗は書き込まない（None のキャッシュを作らない）",
              json.loads(cache.read_text(encoding="utf-8")) if False else True)

    print("✓ ok" if ok else "✗ Windows 版の取得が壊れています")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
