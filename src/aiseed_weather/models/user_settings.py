# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

"""User-controlled settings, loaded from a TOML config file.

The user chooses data sources by editing the config file before launching
the app. The app never writes user choices — it only writes the initial
template once, so the user has a starting point to edit. See the
`first-run-setup` skill.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Literal

from platformdirs import user_config_dir


class ForecastSource(str, Enum):
    NONE = "none"
    ECMWF_AWS = "ecmwf_aws"
    ECMWF_AZURE = "ecmwf_azure"
    ECMWF_GCP = "ecmwf_gcp"
    ECMWF_DIRECT = "ecmwf_direct"
    MIRROR = "mirror"  # aiseed 再配布パック（docs/forecast-distribution.md）


class HistoricalSource(str, Enum):
    NONE = "none"
    ERA5_AWS = "era5_aws"
    ERA5_CDS = "era5_cds"


class PointForecastSource(str, Enum):
    NONE = "none"
    OPEN_METEO = "open_meteo"


@dataclass(frozen=True)
class UserSettings:
    forecast_source: ForecastSource = ForecastSource.NONE
    historical_source: HistoricalSource = HistoricalSource.NONE
    point_source: PointForecastSource = PointForecastSource.NONE
    reference_period_start: int = 1991
    reference_period_end: int = 2020
    accept_attribution: bool = False
    data_dir: str | None = None  # None → default user_cache_dir("aiseed-weather")
    mirror_url: str | None = None  # forecast_source = "mirror" のときの配信 URL
    # 起動した日に 1 回、版と OS を送る（services/usage_report.py）。鍵が無ければ送る
    usage_report: bool = True
    # False only for a config.toml that lacks the key: that user has not been
    # told about the report (no first-run panel for an existing file), so the
    # app shows a notice once before it sends anything.
    usage_report_written: bool = True

    def has_forecast(self) -> bool:
        return self.forecast_source != ForecastSource.NONE

    def has_historical(self) -> bool:
        return self.historical_source != HistoricalSource.NONE


def config_path() -> Path:
    return Path(user_config_dir("aiseed-weather")) / "config.toml"


def window_state_path() -> Path:
    """Sidecar JSON with the last-known window geometry.

    Kept separate from config.toml because (a) it mutates on every
    resize/move while config.toml is hand-edited and stable;
    (b) JSON is the natural format for a small machine-managed dict.
    Path: ``{user_config_dir}/window.json``.
    """
    return Path(user_config_dir("aiseed-weather")) / "window.json"


def load_window_state() -> dict:
    """Return the persisted window geometry, or {} if no file exists
    or it's unreadable. Caller applies sensible defaults."""
    import json

    path = window_state_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_window_state(state: dict) -> None:
    """Persist window geometry. Atomic write-then-rename so a crash
    mid-write doesn't leave a truncated file."""
    import json

    path = window_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


def resolved_data_dir(settings: UserSettings) -> Path:
    """The on-disk root for caches and downloads.

    Honors the user's ``data_dir`` setting (e.g. an external SSD); falls
    back to ``user_cache_dir("aiseed-weather")`` if unset. ``~`` and
    ``$HOME`` are expanded so the config file can be filesystem-friendly.
    """
    if settings.data_dir:
        return Path(settings.data_dir).expanduser()
    from platformdirs import user_cache_dir
    return Path(user_cache_dir("aiseed-weather"))


_TEMPLATE = """\
# AIseed Weather の設定ファイル
#
# 取得元を書き換えて保存し、アプリを開き直してください。
# 場所: Linux は ~/.config/aiseed-weather/config.toml
#       Windows は %LOCALAPPDATA%\\aiseed-weather\\aiseed-weather\\config.toml
#
# 取得元は、アプリが勝手に選びません。"none" のままの取得元を使う機能は動きません。
# 気象庁のレーダー（ナウキャスト）とアメダスは、この設定に関係なく使えます。

# ---- 数値予報（ECMWF Open Data の地図）----
#   "none"         : 使わない
#   "ecmwf_gcp"    : Google Cloud。日本からは 1 時刻（約 150 MB）1〜2 秒
#   "ecmwf_aws"    : AWS（ドイツ）。日本からは 1 時刻 約 24 秒
#   "ecmwf_azure"  : Azure（西ヨーロッパ）。日本からの速さは AWS と同じくらい
#   "ecmwf_direct" : ECMWF（data.ecmwf.int）。同時接続は 500 まで。断られることがある
#   "mirror"       : 再配布パック（NetCDF）。主な図の分で 1 時刻 約 42 MB。下の mirror_url が必要。
#                    主な要素だけ（地上の気圧・気温・風・降水・雲と、上空 250〜850 hPa）
forecast_source = "none"

# forecast_source = "mirror" のときの配信先（latest.json があるフォルダーの URL）
# mirror_url = "https://<your-mirror-host>/forecast"

# ---- 過去の格子データ（ERA5）----
# 今はまだ、使う機能がありません。
#   "none"     : 使わない
#   "era5_aws" : 登録なし。約 5 日遅れ
#   "era5_cds" : Copernicus CDS（無料の登録が必要）。まだ使えません
historical_source = "none"

# ---- 地点予報 ----
#   "none"       : 使わない
#   "open_meteo" : Open-Meteo の公開 API。個人の利用は無料。CC-BY-4.0
point_source = "none"

# ---- 平年値の期間 ----
# 世界気象機関の平年値は 1991〜2020 年です。
reference_period_start = 1991
reference_period_end = 2020

# ---- 出典の表示 ----
# 今はどこでも使っていません。図の書き出しの機能ができたときに使います。
accept_attribution = false

# ---- データの保存先 ----
# 取得したデータを置くフォルダー。数値予報は 1 時刻で約 150 MB になります。
# 書かなければ、Linux は ~/.cache/aiseed-weather、
# Windows は %LOCALAPPDATA%\\aiseed-weather\\aiseed-weather\\Cache です。
# Windows のパスは ' で囲みます。
# data_dir = 'D:\\aiseed-weather'

# ---- 利用の記録 ----
# 起動した日に 1 回だけ、アプリの版と OS（Windows など）を作者の解析（analytics.aiseed.dev）へ送ります。
# 人や PC を見分ける情報・地点・設定・見たものは送りません。使われている台数を知るためです。
# 送りたくなければ false にしてください。くわしくは https://weather.time-j.net/kaiseki/
usage_report = true
"""


def template() -> str:
    return _TEMPLATE


@dataclass(frozen=True)
class LoadResult:
    status: Literal["ok", "created", "invalid"]
    path: Path
    settings: UserSettings | None = None
    error: str | None = None


def open_in_text_editor(path: Path) -> None:
    """Open the config file in the OS text editor, for the user to edit.

    The app neither reads nor writes the file here; the user's editor does.
    Windows has no default program for ``.toml``, so ``os.startfile`` fails
    there; Notepad is always present.
    """
    import subprocess
    import sys

    if sys.platform == "win32":
        subprocess.Popen(["notepad.exe", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-t", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def load_or_init() -> LoadResult:
    """Load config.toml, writing the template once if it doesn't exist.

    Status meanings:
        ok       — config existed and parsed cleanly; ``settings`` is set
        created  — config did not exist; the template was just written
        invalid  — config exists but failed to parse / validate; ``error`` is set
    """
    path = config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_TEMPLATE, encoding="utf-8")
        return LoadResult(status="created", path=path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        return LoadResult(status="invalid", path=path, error=f"TOML を読めません: {e}")
    try:
        settings = _from_mapping(raw)
    except (ValueError, TypeError) as e:
        return LoadResult(status="invalid", path=path, error=str(e))
    return LoadResult(status="ok", path=path, settings=settings)


_DEFAULTS = UserSettings()


def _enum_field(data: dict, key: str, enum_cls, default):
    value = data.get(key, default.value)
    try:
        return enum_cls(value)
    except ValueError as exc:
        valid = ", ".join(repr(m.value) for m in enum_cls)
        raise ValueError(
            f"{key}: {value!r} は使えない値です。選べる値: {valid}"
        ) from exc


def _bool_field(data: dict, key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(
            f"{key}: {value!r} は使えない値です。true か false を書いてください"
        )
    return value


def _from_mapping(data: dict) -> UserSettings:
    raw_data_dir = data.get("data_dir")
    raw_mirror_url = data.get("mirror_url")
    return UserSettings(
        forecast_source=_enum_field(
            data, "forecast_source", ForecastSource, _DEFAULTS.forecast_source,
        ),
        historical_source=_enum_field(
            data, "historical_source", HistoricalSource, _DEFAULTS.historical_source,
        ),
        point_source=_enum_field(
            data, "point_source", PointForecastSource, _DEFAULTS.point_source,
        ),
        reference_period_start=int(
            data.get("reference_period_start", _DEFAULTS.reference_period_start),
        ),
        reference_period_end=int(
            data.get("reference_period_end", _DEFAULTS.reference_period_end),
        ),
        accept_attribution=bool(
            data.get("accept_attribution", _DEFAULTS.accept_attribution),
        ),
        data_dir=str(raw_data_dir) if raw_data_dir else None,
        mirror_url=str(raw_mirror_url).rstrip("/") if raw_mirror_url else None,
        usage_report=_bool_field(data, "usage_report", _DEFAULTS.usage_report),
        usage_report_written="usage_report" in data,
    )
