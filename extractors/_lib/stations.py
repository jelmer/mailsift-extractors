"""Zones of European railway stations, by the name on the ticket.

    from stations import station_zones
    from timezones import localize

    departure = localize(departure, station_zones("Paris Gare du Nord"))

The stations come from Trainline's stations dataset,
https://github.com/trainline-eu/stations, which is a git submodule in
`trainline-stations` next to this file.
"""

from __future__ import annotations

import csv
from functools import cache
from pathlib import Path

from timezones import words

_DATASET = Path(__file__).with_name("trainline-stations") / "stations.csv"

# How "saint" gets written, in the languages of the stations named after one.
_SAINT = frozenset({"saint", "sainte", "san", "sankt", "sint", "st", "ste"})


def station_words(name: str) -> tuple[str, ...]:
    """The words of a station's name, as the table has them."""
    return tuple("st" if word in _SAINT else word for word in words(name))


def _names() -> set[tuple[tuple[str, ...], str]]:
    """Every name in the dataset, with the zone of its station.

    Besides its own name a station carries the name of its town in
    other languages (`Londres`), which count when they are in the Latin
    alphabet.
    """
    try:
        source = _DATASET.open(encoding="utf-8", newline="")
    except FileNotFoundError as e:
        raise FileNotFoundError(
            f"{_DATASET} is missing; run `git submodule update --init`"
        ) from e
    names = set()
    with source:
        rows = csv.reader(source, delimiter=";")
        header = next(rows)
        name_column = header.index("name")
        zone_column = header.index("time_zone")
        town_columns = [
            at for at, column in enumerate(header) if column.startswith("info:")
        ]
        for row in rows:
            zone = row[zone_column]
            if not zone:
                raise ValueError(f"station {row[name_column]!r} has no timezone")
            names.add((station_words(row[name_column]), zone))
            for at in town_columns:
                if row[at] and row[at].isascii():
                    names.add((station_words(row[at]), zone))
    return names


@cache
def _stations() -> tuple[
    dict[tuple[str, ...], frozenset[str]], dict[tuple[str, ...], frozenset[str]]
]:
    """The zones of the stations by name, and by each run of words that
    starts a name."""
    named: dict[tuple[str, ...], set[str]] = {}
    starting: dict[tuple[str, ...], set[str]] = {}
    for given, zone in _names():
        if not given:
            continue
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
