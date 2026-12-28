# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
from zoneinfo import ZoneInfo

from aiseed_weather.models.places import Place, load_places, search_places


def test_bundled_list_is_usable():
    places = load_places()
    assert len(places) > 1700
    for p in places:
        assert p.name and p.note
        assert -90 <= p.latitude <= 90 and -180 <= p.longitude <= 180
    for name in {p.timezone for p in places}:
        ZoneInfo(name)


def test_kanji_hiragana_and_katakana_find_the_same_place():
    for query in ("徳島", "とくしま", "トクシマ", "ﾄｸｼﾏ"):
        first = search_places(query)[0]
        assert (first.name, first.note, first.timezone) == ("徳島", "アメダス", "Asia/Tokyo")


def test_world_city():
    assert search_places("パリ")[0].note == "フランス"


def test_same_name_keeps_both_with_their_own_coordinates():
    found = [p for p in search_places("府中") if p.name == "府中"]
    assert len(found) == 2
    assert (found[0].latitude, found[0].longitude) != (found[1].latitude, found[1].longitude)


def test_prefix_before_partial_and_limit():
    places = [
        Place("東広島", "ヒガシヒロシマ", 0, 0, "UTC", "x"),
        Place("広島", "ヒロシマ", 0, 0, "UTC", "x"),
    ]
    assert [p.name for p in search_places("ひろ", places)] == ["広島", "東広島"]
    assert len(search_places("ア")) == 20


def test_no_match_and_blank():
    assert search_places("存在しない地名zz") == []
    assert search_places("  ") == []
