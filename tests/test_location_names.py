# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Yasuhiro / AIseed
from aiseed_weather.models.point_location import Location, with_unique_name

TOKYO = Location.new("府中", 35.6833, 139.4833)
HIROSHIMA = Location.new("府中", 34.5617, 133.2317)


def test_a_new_name_is_kept():
    assert with_unique_name(TOKYO, []) is TOKYO


def test_the_second_place_of_a_name_gets_its_coordinates():
    added = with_unique_name(HIROSHIMA, [TOKYO])
    assert added.name == "府中（34.56, 133.23）"
    assert (added.latitude, added.longitude) == (34.5617, 133.2317)


def test_the_same_point_is_not_added_twice():
    assert with_unique_name(TOKYO, [TOKYO]) is None
    second = with_unique_name(HIROSHIMA, [TOKYO])
    assert with_unique_name(HIROSHIMA, [TOKYO, second]) is None


def test_points_that_round_alike_still_get_different_names():
    second = with_unique_name(HIROSHIMA, [TOKYO])
    near = Location.new("府中", 34.5619, 133.2318)
    assert with_unique_name(near, [TOKYO, second]).name == "府中（34.56, 133.23） 2"


def test_another_name_at_the_same_point_is_allowed():
    other = Location.new("自宅", 35.6833, 139.4833)
    assert with_unique_name(other, [TOKYO]) is other
