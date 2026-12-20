"""Tests for the shared timezone helpers."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))

from timezones import localize, words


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
