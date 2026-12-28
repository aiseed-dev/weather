# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed

import re
import tomllib

import pytest

from aiseed_weather.models import user_settings
from aiseed_weather.models.user_settings import (
    ForecastSource,
    HistoricalSource,
    PointForecastSource,
    UserSettings,
)


@pytest.fixture
def fake_config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(user_settings, "config_path", lambda: path)
    return path


def test_defaults_are_neutral():
    # The dataclass defaults must not pick any source; the user must choose
    # by editing the config file.
    s = UserSettings()
    assert s.forecast_source == ForecastSource.NONE
    assert s.historical_source == HistoricalSource.NONE
    assert s.point_source == PointForecastSource.NONE
    assert s.accept_attribution is False


def test_load_or_init_creates_template_when_missing(fake_config):
    assert not fake_config.exists()
    result = user_settings.load_or_init()
    assert result.status == "created"
    assert result.path == fake_config
    assert fake_config.exists()
    # The template must be parseable TOML and expose every user-editable key.
    parsed = tomllib.loads(fake_config.read_text(encoding="utf-8"))
    assert parsed["forecast_source"] == "none"
    assert parsed["historical_source"] == "none"
    assert parsed["point_source"] == "none"
    assert parsed["accept_attribution"] is False


def test_load_or_init_parses_valid_config(fake_config):
    fake_config.parent.mkdir(parents=True, exist_ok=True)
    fake_config.write_text(
        "\n".join(
            [
                'forecast_source = "ecmwf_aws"',
                'historical_source = "era5_aws"',
                'point_source = "open_meteo"',
                "reference_period_start = 1981",
                "reference_period_end = 2010",
                "accept_attribution = true",
                'data_dir = "/mnt/wxdata/aiseed"',
            ],
        ),
        encoding="utf-8",
    )
    result = user_settings.load_or_init()
    assert result.status == "ok"
    s = result.settings
    assert s.forecast_source == ForecastSource.ECMWF_AWS
    assert s.historical_source == HistoricalSource.ERA5_AWS
    assert s.point_source == PointForecastSource.OPEN_METEO
    assert s.reference_period_start == 1981
    assert s.reference_period_end == 2010
    assert s.accept_attribution is True
    assert s.data_dir == "/mnt/wxdata/aiseed"


def test_resolved_data_dir_defaults_to_user_cache(monkeypatch):
    from platformdirs import user_cache_dir
    s = UserSettings()  # data_dir is None
    assert user_settings.resolved_data_dir(s) == \
        __import__("pathlib").Path(user_cache_dir("aiseed-weather"))


def test_resolved_data_dir_honors_setting_and_expands_tilde(monkeypatch, tmp_path):
    # Windows の Python は ~ を HOME ではなく USERPROFILE から展開する
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    s = UserSettings(data_dir="~/wxdata")
    assert user_settings.resolved_data_dir(s) == tmp_path / "wxdata"


def test_load_or_init_reports_invalid_enum(fake_config):
    fake_config.parent.mkdir(parents=True, exist_ok=True)
    fake_config.write_text('forecast_source = "ecmwf_typo"\n', encoding="utf-8")
    result = user_settings.load_or_init()
    assert result.status == "invalid"
    assert "forecast_source" in result.error
    assert "ecmwf_typo" in result.error


def test_load_or_init_reports_toml_syntax_error(fake_config):
    fake_config.parent.mkdir(parents=True, exist_ok=True)
    # Unterminated string is a TOML parse error.
    fake_config.write_text('forecast_source = "ecmwf_aws\n', encoding="utf-8")
    result = user_settings.load_or_init()
    assert result.status == "invalid"
    assert "TOML" in result.error


def test_load_or_init_ignores_unknown_keys(fake_config):
    # Forward-compat: a future version may add keys; older code must still load.
    fake_config.parent.mkdir(parents=True, exist_ok=True)
    fake_config.write_text(
        "\n".join(
            [
                'forecast_source = "ecmwf_aws"',
                'future_field_xyz = "value"',
            ],
        ),
        encoding="utf-8",
    )
    result = user_settings.load_or_init()
    assert result.status == "ok"
    assert result.settings.forecast_source == ForecastSource.ECMWF_AWS


def test_template_loads_with_every_source_none_and_lists_every_value():
    text = user_settings.template()
    raw = tomllib.loads(text)
    settings = user_settings._from_mapping(raw)
    assert settings == UserSettings()
    for key, enum_cls in (
        ("forecast_source", ForecastSource),
        ("historical_source", HistoricalSource),
        ("point_source", PointForecastSource),
    ):
        assert raw[key] == "none"
        # The values listed in the comment block right above the key.
        block = text.split(f'\n{key} = "none"')[0].rsplit("# ----", 1)[1]
        listed = re.findall(r'^#\s+"(\w+)"\s+:', block, re.MULTILINE)
        assert sorted(listed) == sorted(m.value for m in enum_cls)
