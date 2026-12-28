# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""Place names bundled with the app, for adding a location by name.

data/places.json is built by tools/make_places.py. Searching is local: what
the user types is not sent anywhere.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PLACES_FILE = Path(__file__).resolve().parents[1] / "data" / "places.json"

_HIRAGANA_TO_KATAKANA = {code: code + 0x60 for code in range(0x3041, 0x3097)}


@dataclass(frozen=True)
class Place:
    name: str
    kana: str
    latitude: float
    longitude: float
    timezone: str
    note: str  # country, or アメダス for a Japanese station


@lru_cache(maxsize=1)
def load_places() -> tuple[Place, ...]:
    data = json.loads(PLACES_FILE.read_text(encoding="utf-8"))
    return tuple(Place(*row) for row in data["places"])


def _fold(text: str) -> str:
    """Hiragana, katakana and half-width kana compare equal."""
    normalized = unicodedata.normalize("NFKC", text).strip().casefold()
    return normalized.translate(_HIRAGANA_TO_KATAKANA)


def search_places(
    query: str, places: Sequence[Place] | None = None, limit: int = 20,
) -> list[Place]:
    """Places whose name or reading starts with ``query``, then those that
    merely contain it, at most ``limit``."""
    wanted = _fold(query)
    if not wanted:
        return []
    starts: list[Place] = []
    contains: list[Place] = []
    for place in load_places() if places is None else places:
        keys = (_fold(place.name), _fold(place.kana))
        if any(key.startswith(wanted) for key in keys):
            starts.append(place)
        elif any(wanted in key for key in keys):
            contains.append(place)
    return (starts + contains)[:limit]
