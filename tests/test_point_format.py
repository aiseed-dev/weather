# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
"""Numbers on the point-forecast cards."""
import pytest

from aiseed_weather.components.point_forecast_view import _format_value


@pytest.mark.parametrize(("value", "fmt", "want"), [
    (-0.3, ".0f", "0"), (-0.04, ".1f", "0.0"), (0.0, ".0f", "0"),
    (-0.6, ".0f", "-1"), (-12.34, ".1f", "-12.3"), (None, ".0f", "—"), ("x", ".0f", "—"),
])
def test_format_value(value, fmt, want):
    assert _format_value(value, fmt=fmt) == want
