"""Zones of European railway stations, by the name on the ticket.

    from stations import station_zones
    from timezones import localize

    departure = localize(departure, station_zones("Paris Gare du Nord"))

The names come from `station-timezones.tsv`, which `update-stations.py`
derives from Trainline's stations dataset.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from timezones import words

_TABLE = Path(__file__).with_name("station-timezones.tsv")

# How "saint" gets written, in the languages of the stations named after one.
_SAINT = frozenset({"saint", "sainte", "san", "sankt", "sint", "st", "ste"})


def station_words(name: str) -> tuple[str, ...]:
    """The words of a station's name, as the table has them."""
    return tuple("st" if word in _SAINT else word for word in words(name))


@cache
def _stations() -> tuple[
    dict[tuple[str, ...], frozenset[str]], dict[tuple[str, ...], frozenset[str]]
]:
    """The zones of the stations by name, and by each run of words that
    starts a name."""
    named: dict[tuple[str, ...], set[str]] = {}
    starting: dict[tuple[str, ...], set[str]] = {}
    with _TABLE.open(encoding="utf-8") as table:
        for line in table:
            if line.startswith("#"):
                continue
            name, zone = line.rstrip("\n").split("\t")
            given = tuple(name.split(" "))
            named.setdefault(given, set()).add(zone)
            for length in range(2, len(given)):
                starting.setdefault(given[:length], set()).add(zone)
    return (
        {name: frozenset(zones) for name, zones in named.items()},
        {start: frozenset(zones) for start, zones in starting.items()},
    )


def station_zones(name: str) -> frozenset[str]:
    """The zones a station could be in.

    Operators abbreviate and extend station names as they please
    (`London St Pancras Int'l`), so a name that is not known as it
    stands is taken to be one of the stations that share its leading
    words, as many of them as any does and at least two. A single word
    is too little to go by: `Porto` starts stations in Italy as well.
    """
    given = station_words(name)
    named, starting = _stations()
    if given in named:
        return named[given]
    for length in range(len(given), 1, -1):
        if given[:length] in starting:
            return starting[given[:length]]
    return frozenset()
