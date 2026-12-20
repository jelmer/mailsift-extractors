"""Tests for the shared timezone lookups."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))

from timezones import (
    abbreviation_offset,
    address_zones,
    airport_zones,
    country_zones,
    european_countries,
    localize,
    town_zones,
    us_state_zones,
    words,
)


def test_localize_attaches_the_offset_in_force():
    assert localize(datetime(2024, 7, 16, 8, 45), "Europe/Amsterdam") == datetime(
        2024, 7, 16, 8, 45, tzinfo=timezone(timedelta(hours=2))
    )
    assert (
        localize(datetime(2024, 1, 16, 8, 45), "Europe/Amsterdam").isoformat()
        == "2024-01-16T08:45:00+01:00"
    )


def test_localize_accepts_zones_that_agree():
    assert (
        localize(
            datetime(2024, 7, 16, 8, 45), ["Europe/Paris", "Europe/Berlin"]
        ).isoformat()
        == "2024-07-16T08:45:00+02:00"
    )


def test_localize_leaves_unknown_and_disputed_times_floating():
    when = datetime(2024, 7, 16, 8, 45)
    assert localize(when, []) == when
    assert localize(when, ["Europe/London", "Europe/Paris"]) == when


def test_localize_leaves_the_repeated_hour_floating():
    when = datetime(2024, 10, 27, 1, 30)
    assert localize(when, "Europe/London") == when
    assert (
        localize(datetime(2024, 10, 27, 2, 30), "Europe/London").isoformat()
        == "2024-10-27T02:30:00+00:00"
    )


def test_localize_rejects_a_time_that_has_a_zone():
    with pytest.raises(ValueError):
        localize(datetime(2024, 7, 16, 8, 45, tzinfo=UTC), "Europe/London")


def test_words_ignore_case_accents_and_punctuation():
    assert words("Tromsø") == words("TROMSO") == ("tromso",)
    assert words("London St Pancras Int'l") == ("london", "st", "pancras", "intl")
    assert words("Köln Messe/Deutz") == ("koln", "messe", "deutz")


def test_airport_by_code():
    assert airport_zones("AMS") == {"Europe/Amsterdam"}
    assert airport_zones(" lhr ") == {"Europe/London"}
    assert airport_zones("LON") == {"Europe/London"}
    assert airport_zones("ZZZ") == frozenset()
    assert airport_zones(None) == frozenset()


def test_airport_by_name():
    assert airport_zones(name="Schiphol") == {"Europe/Amsterdam"}
    assert airport_zones(name="Amsterdam") == {"Europe/Amsterdam"}
    assert airport_zones(name="London Luton") == {"Europe/London"}
    assert airport_zones(name="Oslo-Gardermoen") == {"Europe/Oslo"}
    assert airport_zones(name="Frankfurt International Airport") == {"Europe/Berlin"}
    assert airport_zones(name="Alphaville") == frozenset()
    assert airport_zones(name="Airport") == frozenset()


def test_airport_name_shared_between_zones_returns_them_all():
    assert airport_zones(name="London") == {
        "Europe/London",
        "America/Toronto",
        "America/New_York",
    }
    assert airport_zones(name="Lima") == {"America/Lima", "America/New_York"}


def test_airport_hint_narrows_a_shared_name():
    assert airport_zones(name="London", hint="UK") == {"Europe/London"}
    assert airport_zones(name="Lima", hint="Peru") == {"America/Lima"}
    assert airport_zones(name="Heathrow", hint="London") == {"Europe/London"}
    assert airport_zones(name="Los Angeles", hint="USA") == {"America/Los_Angeles"}
    assert airport_zones(name="Manchester", hint="United Kingdom") == {"Europe/London"}


def test_airport_hint_that_fits_nothing_rules_the_name_out():
    assert airport_zones(name="Barcelona", hint="Spanje") == frozenset()
    assert airport_zones(name="Central", hint="Stockholm") == frozenset()


def test_airport_name_spelling():
    assert airport_zones(name="Tromso") == {"Europe/Oslo"}
    assert airport_zones(name="Los Angeles Int'l Airport", hint="US") == {
        "America/Los_Angeles"
    }


def test_airport_code_wins_over_name():
    assert airport_zones("AMS", name="London") == {"Europe/Amsterdam"}
    assert airport_zones("ZZZ", name="Schiphol") == {"Europe/Amsterdam"}


def test_country_zones():
    assert country_zones("NL") == {"Europe/Amsterdam"}
    assert country_zones("Netherlands") == {"Europe/Amsterdam"}
    assert country_zones("United Kingdom") == {"Europe/London"}
    assert country_zones("Germany") == {"Europe/Berlin", "Europe/Busingen"}
    assert country_zones("Atlantis") == frozenset()
    assert len(country_zones("Australia")) > 1


def test_country_zones_narrowed_by_city():
    assert country_zones("Spain", "Madrid") == {"Europe/Madrid"}
    assert country_zones("Australia", "Perth") == {"Australia/Perth"}
    assert country_zones("Spain", "Nowhere") == country_zones("Spain")


def test_address_as_postal_address():
    assert address_zones(
        {"@type": "PostalAddress", "addressLocality": "Puno", "addressCountry": "Peru"}
    ) == {"America/Lima"}
    assert address_zones(
        {"addressLocality": "Sydney", "addressCountry": {"name": "Australia"}}
    ) == {"Australia/Sydney"}
    assert address_zones({"addressLocality": "London", "postalCode": "EC1A 1AA"}) == {
        "Europe/London"
    }
    assert address_zones({"addressLocality": "Springfield"}) == frozenset()


def test_address_on_one_line():
    assert address_zones("1 Example Street, Amsterdam, 1011 AB, Netherlands") == {
        "Europe/Amsterdam"
    }
    assert address_zones("Avenue du Boulevard 17, Brussels, BE") == {"Europe/Brussels"}
    assert address_zones("1 Example Street, London EX1 1EX") == {"Europe/London"}
    assert address_zones("AA1 7DY") == {"Europe/London"}
    assert address_zones("1 Example Street, Madrid, 28001, Spain") == {"Europe/Madrid"}
    assert address_zones("1 Example Street, Springfield") == frozenset()
    assert address_zones(None) == frozenset()


def test_address_ending_in_a_us_state_is_not_a_country():
    assert address_zones("1 Example Street, Alphaville, CA") == frozenset()


def test_gibraltar_postcode_is_not_british_time():
    assert address_zones("1 Example Street, Gibraltar GX11 1AA") == frozenset()


def test_us_state_zones():
    assert us_state_zones("NY") == {"America/New_York"}
    assert us_state_zones(" hi ") == {"Pacific/Honolulu"}
    # Florida is split between Eastern and Central time.
    assert us_state_zones("FL") == frozenset()
    assert us_state_zones(None) == frozenset()


def test_us_addresses_go_by_state():
    assert us_state_zones("California") == {"America/Los_Angeles"}
    assert country_zones("US", "Mountain View", "California") == {"America/Los_Angeles"}
    # A town's name says too little about where in the US it is.
    assert country_zones("US", "Mountain View") == country_zones("US")
    assert address_zones("1 Example Road, Mountain View, CA 94040, United States") == {
        "America/Los_Angeles"
    }
    assert address_zones(
        {"addressRegion": "NY", "addressCountry": "US", "addressLocality": "Paris"}
    ) == {"America/New_York"}
    # Florida keeps two times; the town says which.
    assert address_zones("1 Example Road, Pensacola, FL 32501, USA") == {
        "America/Chicago"
    }
    assert address_zones("1 Example Road, Alphaville, FL 32501, USA") == country_zones(
        "US"
    )
    assert us_state_zones("FL", "Miami") == {"America/New_York"}


def test_country_zones_narrowed_by_region():
    assert country_zones("Australia", "Nowhere", "Tasmania") == {"Australia/Hobart"}
    assert country_zones("Canada", region="Alberta") == {"America/Edmonton"}


def test_abbreviation_offset():
    assert abbreviation_offset("BST") == timezone(timedelta(hours=1))
    assert abbreviation_offset("cest") == timezone(timedelta(hours=2))
    assert abbreviation_offset("EST") is None
    assert abbreviation_offset(None) is None


def test_town_zones():
    europe = european_countries()
    assert town_zones("Harwich", europe) == {"Europe/London"}
    assert town_zones("Den Haag", europe) == {"Europe/Amsterdam"}
    assert town_zones("KÖLN", europe) == {"Europe/Berlin"}
    assert town_zones("Saint-Malo", europe) == town_zones("St Malo", europe)
    # A name means little without knowing roughly where to look.
    assert town_zones("Paris", ["US"]) == {"America/Chicago"}
    assert town_zones("Alphaville", europe) == frozenset()
    assert town_zones("", europe) == frozenset()


def test_town_zones_wants_the_whole_name():
    # Hook is a town in Hampshire.
    assert town_zones("Hook of Holland", european_countries()) == frozenset()


def test_town_shared_between_zones_returns_them_all():
    assert town_zones("Brest", european_countries()) == {
        "Europe/Paris",
        "Europe/Minsk",
    }
