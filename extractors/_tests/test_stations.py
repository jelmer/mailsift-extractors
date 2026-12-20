"""Tests for the railway station lookup."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_lib"))

from stations import station_zones


def test_station_by_name():
    assert station_zones("Rotterdam Centraal") == {"Europe/Amsterdam"}
    assert station_zones("Basel Bad Bf") == {"Europe/Zurich"}
    assert station_zones("KÖLN HBF") == {"Europe/Berlin"}
    assert station_zones("Frankfurt(Main)Hbf") == {"Europe/Berlin"}
    assert station_zones("London") == {"Europe/London"}
    # The town a station is in, as other languages have it.
    assert station_zones("Londen") == {"Europe/London"}


def test_station_by_the_words_its_name_starts_with():
    assert station_zones("London St Pancras Int'l") == {"Europe/London"}
    assert station_zones("Paris Montparnasse 1 Et 2") == {"Europe/Paris"}


def test_one_shared_word_is_not_enough():
    # Porto is in Portugal, Porto Torres in Italy.
    assert station_zones("Porto") == {"Europe/Lisbon"}
    assert station_zones("Porto Nowhere") == frozenset()
    assert station_zones("Paris Nord") == frozenset()


def test_unknown_station():
    assert station_zones("Alpha International") == frozenset()
    assert station_zones("") == frozenset()
