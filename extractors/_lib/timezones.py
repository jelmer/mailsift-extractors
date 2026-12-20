"""Work out which UTC offset a local time read from a mail is in.

Mail states times as wall-clock times at some place: a departure
airport, a hotel, a delivery address. An extractor that knows the place
passes the zones it could be in to `localize()`, which attaches the UTC
offset when they agree on one and otherwise leaves the time floating. A
floating time is better than a wrong offset, so the lookups here return
every candidate rather than picking the likeliest.

    from timezones import airport_zones, localize

    departure = localize(departure, airport_zones("AMS"))
    reservation["departureTime"] = departure.isoformat()
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any
from zoneinfo import TZPATH, ZoneInfo


def localize(when: datetime, zones: str | Iterable[str]) -> datetime:
    """Attach a UTC offset to the wall-clock time `when`.

    `zones` names the IANA zone the time is in, or every zone it could
    be in. `when` comes back unchanged, so still floating, unless they
    all put it at the same offset: no candidates, candidates that
    disagree, and a time that falls in the repeated hour when the
    clocks go back all leave it alone.
    """
    if when.tzinfo is not None:
        raise ValueError(f"{when!r} already has a timezone")
    if isinstance(zones, str):
        zones = (zones,)
    offsets = {
        when.replace(tzinfo=ZoneInfo(zone), fold=fold).utcoffset()
        for zone in zones
        for fold in (0, 1)
    }
    if len(offsets) != 1:
        return when
    (offset,) = offsets
    if offset is None:
        return when
    return when.replace(tzinfo=timezone(offset))


# Letters that Unicode does not decompose into a base letter and an accent.
_UNACCENTED = str.maketrans(
    {"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "'": "", "’": ""}
)


# Abbreviations that mail from European vendors uses for one offset only,
# in hours east of UTC. IST, CST, EST and the like are left out: each
# stands for several.
_ABBREVIATION_OFFSETS = {
    "UTC": 0,
    "GMT": 0,
    "BST": 1,
    "CET": 1,
    "CEST": 2,
    "EET": 2,
    "EEST": 3,
}


def abbreviation_offset(abbreviation: str | None) -> timezone | None:
    """The UTC offset a zone abbreviation printed next to a time stands for.

    None for an abbreviation that is unknown or used for several offsets.
    """
    # TODO(jelmer): North American and Australian abbreviations, which
    # need to know the country to tell apart.
    hours = _ABBREVIATION_OFFSETS.get((abbreviation or "").strip().upper())
    return None if hours is None else timezone(timedelta(hours=hours))


def words(text: str) -> tuple[str, ...]:
    """The words of a place name, for comparing it with another spelling.

    Case, accents and punctuation are dropped, so `Tromsø` and `TROMSO`
    or `Int'l` and `Intl` come out the same.
    """
    folded = unicodedata.normalize("NFKD", text.casefold().translate(_UNACCENTED))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return tuple(re.findall(r"[a-z0-9]+", folded))


def _tokens(text: str) -> frozenset[str]:
    return frozenset(words(text))


# Words vendors add to or leave off an airport's name at will.
_AIRPORT_NOISE = frozenset(
    {"airport", "apt", "arpt", "aeroport", "aeropuerto", "int", "intl", "international"}
)


@dataclass(frozen=True)
class _Airport:
    zone: str
    country: str
    name: frozenset[str]
    city: frozenset[str]
    region: frozenset[str]
    # Everything a vendor might add to say which one it means.
    context: frozenset[str]


@cache
def _airports() -> dict[str, _Airport]:
    import airportsdata

    airports = {}
    for code, row in airportsdata.load("IATA").items():
        city = _tokens(row["city"])
        airports[code] = _Airport(
            zone=row["tz"],
            country=row["country"],
            name=_tokens(row["name"]) - _AIRPORT_NOISE,
            city=city,
            region=_tokens(row["subd"]),
            context=city
            | _tokens(row["subd"])
            | _country_words().get(row["country"], _tokens(row["country"])),
        )
    return airports


@cache
def _metropolitan_areas() -> dict[str, list[str]]:
    import airportsdata

    return {
        code: list(area["airports"])
        for code, area in airportsdata.load_iata_macs().items()
    }


def airport_zones(
    iata: str | None = None, *, name: str | None = None, hint: str | None = None
) -> frozenset[str]:
    """The zones an airport could be in.

    `iata` is its three-letter code, or the code of a metropolitan area
    (`LON`). Without a code the airport is looked up by `name`, which
    may be the airport's name, its city or both (`Schiphol`, `Oslo`,
    `London Luton`); `hint` is anything else the mail says about where
    it is, such as a city or country, and only airports it fits are
    considered. A name can match airports in several zones, and all of
    them come back.
    """
    if iata:
        code = iata.strip().upper()
        if code in _airports():
            return frozenset({_airports()[code].zone})
        if code in _metropolitan_areas():
            return frozenset(
                _airports()[member].zone
                for member in _metropolitan_areas()[code]
                if member in _airports()
            )
    if not name:
        return frozenset()
    wanted = _tokens(name) - _AIRPORT_NOISE
    if not wanted:
        return frozenset()
    context = _tokens(hint or "")
    fitting = [a for a in _airports().values() if context <= a.context]
    # An airport or city of exactly this name, or failing that any whose
    # name and city have all of its words.
    candidates = [a for a in fitting if wanted in (a.name, a.city)] or [
        a for a in fitting if wanted <= a.name | a.city
    ]
    return frozenset(a.zone for a in candidates)


def _tzdata_table(name: str) -> list[list[str]]:
    """The rows of one of the tab-separated tables that ship with tzdata."""
    for directory in TZPATH:
        path = Path(directory) / name
        if path.exists():
            text = path.read_text(encoding="utf-8")
            break
    else:
        # No system zoneinfo (Windows); the tzdata package carries the same files.
        text = (resources.files("tzdata.zoneinfo") / name).read_text(encoding="utf-8")
    return [
        line.split("\t")
        for line in text.splitlines()
        if line and not line.startswith("#")
    ]


@cache
def _country_names() -> dict[str, str]:
    return {row[0]: row[1] for row in _tzdata_table("iso3166.tab")}


# What mail calls a country when it isn't the name tzdata uses.
_COUNTRY_ALIASES = {
    "czechia": "CZ",
    "england": "GB",
    "great britain": "GB",
    "holland": "NL",
    "northern ireland": "GB",
    "republic of ireland": "IE",
    "scotland": "GB",
    "the netherlands": "NL",
    "uk": "GB",
    "united kingdom": "GB",
    "united states of america": "US",
    "usa": "US",
    "wales": "GB",
}


@cache
def _country_codes() -> dict[str, str]:
    codes = {name.casefold(): code for code, name in _country_names().items()}
    codes.update(_COUNTRY_ALIASES)
    return codes


@cache
def _country_words() -> dict[str, frozenset[str]]:
    """Every word a country goes by, including its ISO code."""
    by_code = {code: {code.casefold()} for code in _country_names()}
    for name, code in _country_codes().items():
        by_code[code].update(words(name))
    return {code: frozenset(names) for code, names in by_code.items()}


@cache
def _zones_by_country() -> dict[str, frozenset[str]]:
    zones: dict[str, set[str]] = {}
    for row in _tzdata_table("zone.tab"):
        zones.setdefault(row[0], set()).add(row[2])
    return {code: frozenset(names) for code, names in zones.items()}


def _country_code(country: str) -> str | None:
    country = country.strip()
    if len(country) == 2 and country.upper() in _zones_by_country():
        return country.upper()
    return _country_codes().get(country.casefold())


@dataclass(frozen=True)
class _City:
    zone: str
    # The state's postal abbreviation in the US, a number elsewhere.
    region: str


@cache
def _cities_by_country() -> dict[str, list[dict[str, Any]]]:
    import geonamescache

    cities: dict[str, list[dict[str, Any]]] = {}
    # Smaller places share their names too widely to tell apart.
    gazetteer = geonamescache.GeonamesCache(min_city_population=15000)
    for city in gazetteer.get_cities().values():
        cities.setdefault(city["countrycode"], []).append(city)
    return cities


@cache
def _city_index(country: str) -> dict[tuple[str, ...], frozenset[_City]]:
    """The cities of a country by each of the names they go by."""
    index: dict[tuple[str, ...], set[_City]] = {}
    for row in _cities_by_country().get(country, ()):
        city = _City(zone=row["timezone"], region=row["admin1code"])
        index.setdefault(words(row["name"]), set()).add(city)
        for name in row["alternatenames"]:
            # GeoNames lists abbreviations and other scripts as names too.
            if len(name) > 3 and name.isascii():
                index.setdefault(words(name), set()).add(city)
    index.pop((), None)
    return {name: frozenset(cities) for name, cities in index.items()}


@cache
def european_countries() -> frozenset[str]:
    """The ISO codes of the countries of Europe, for `town_zones()`."""
    import geonamescache

    countries = geonamescache.GeonamesCache().get_countries()
    return frozenset(
        code for code, row in countries.items() if row["continentcode"] == "EU"
    )


def town_zones(name: str, countries: Iterable[str]) -> frozenset[str]:
    """The zones of the towns called `name`, in any of their spellings.

    `countries` are the ISO codes of where the town can be, which a
    name needs to mean much: pass the vendor's own country, or
    `european_countries()` for one that operates across the continent.
    Only towns of some size are known.

    The whole of `name` has to be the town. Taking the start of a
    longer name for one finds Hook in Hampshire in `Hook of Holland`.
    """
    given = words(name)
    return frozenset(
        city.zone
        for country in set(countries)
        for city in _city_index(country).get(given, ())
    )


def country_zones(
    country: str, locality: str | None = None, region: str | None = None
) -> frozenset[str]:
    """The zones of a country, given as its ISO 3166 code or English name.

    A country with more than one zone returns them all, unless
    `locality` names a town in it or `region` a state or province,
    which then stand in for it. A town in the United States only counts
    together with its state, since too many share a name with one in
    another state.

    Only towns of some size are known, so in a country with several
    zones a small town leaves all of them standing.
    """
    code = _country_code(country)
    if code is None:
        return frozenset()
    if code == "US":
        return us_state_zones(region, locality) or _zones_by_country()[code]
    if locality and (cities := _city_index(code).get(words(locality))):
        return frozenset(city.zone for city in cities)
    if region and (wanted := _tokens(region)):
        local = frozenset(
            a.zone
            for a in _airports().values()
            if a.country == code and a.region == wanted
        )
        if local:
            return local
    return _zones_by_country()[code]


# GX11 is Gibraltar, which keeps Central European Time.
_UK_POSTCODE = re.compile(r"\b(?!GX)[A-Z]{1,2}[0-9][A-Z0-9]? ?[0-9][A-Z]{2}$")


# The US states that keep a single time throughout. The others are split
# between two zones or, in Arizona, between observing DST and not, and
# the smaller part is often too thinly populated to show up in a list of
# towns, so this can't be worked out from one.
_US_STATE_ZONES = {
    state: zone
    for zone, states in {
        "America/New_York": "CT DC DE GA MA MD ME NC NH NJ NY OH PA RI SC VA VT WV",
        "America/Chicago": "AL AR IA IL LA MN MO MS OK WI",
        "America/Denver": "CO MT NM UT WY",
        "America/Los_Angeles": "CA WA",
        "Pacific/Honolulu": "HI",
    }.items()
    for state in states.split()
}


@cache
def _us_state_codes() -> dict[str, str]:
    import geonamescache

    states = geonamescache.GeonamesCache().get_us_states()
    return {row["name"].casefold(): code for code, row in states.items()}


def _us_state_code(state: str | None) -> str | None:
    """The postal abbreviation of a US state given by it or by its name."""
    state = (state or "").strip()
    if len(state) == 2:
        return state.upper()
    return _us_state_codes().get(state.casefold())


def us_state_zones(state: str | None, town: str | None = None) -> frozenset[str]:
    """The zone of a US state, given as its name or postal abbreviation.

    A state that is split between zones has none, unless `town` is a
    town in it that is known.
    """
    code = _us_state_code(state)
    local = frozenset(
        city.zone
        for city in _city_index("US").get(words(town or ""), ())
        if city.region == code
    )
    if local:
        return local
    zone = _US_STATE_ZONES.get(code or "")
    return frozenset({zone} if zone else ())


# A state as US addresses write it, with or without the ZIP code.
_US_STATE_PART = re.compile(r"(?P<state>[A-Za-z ]+?)(?: [0-9]{5}(?:-[0-9]{4})?)?")


# Two letters at the end of a written-out address are as likely a US
# state as a country, and these are both.
_AMBIGUOUS_CODES = frozenset(
    {"AL", "AR", "AZ", "CA", "CO", "DE", "GA", "ID", "IL", "IN", "KY", "LA", "MA"}
    | {"MD", "ME", "MN", "MO", "MS", "MT", "NC", "NE", "PA", "SC", "SD", "TN", "VA"}
)


def address_zones(address: str | Mapping[str, Any] | None) -> frozenset[str]:
    """The zones a postal address could be in.

    Takes a schema.org `PostalAddress` or an address written out on one
    line. The latter is read from its end: a country after the last
    comma, or failing that a UK postcode.
    """
    if not address:
        return frozenset()
    if isinstance(address, Mapping):
        country = address.get("addressCountry")
        if isinstance(country, Mapping):
            country = country.get("name")
        if isinstance(country, str):
            locality = address.get("addressLocality")
            region = address.get("addressRegion")
            zones = country_zones(
                country,
                locality if isinstance(locality, str) else None,
                region if isinstance(region, str) else None,
            )
            if zones:
                return zones
        postcode = address.get("postalCode")
        if isinstance(postcode, str) and _UK_POSTCODE.search(postcode.strip().upper()):
            return frozenset({"Europe/London"})
        return frozenset()
    parts = [part.strip() for part in address.split(",")]
    code = None if parts[-1].upper() in _AMBIGUOUS_CODES else _country_code(parts[-1])
    if code is not None:
        zones = _zones_by_country()[code]
        for at, part in enumerate(parts[:-1]):
            if code == "US":
                state = _US_STATE_PART.fullmatch(part)
                local = country_zones(
                    code,
                    parts[at - 1] if at else None,
                    state.group("state") if state else None,
                )
            else:
                local = country_zones(code, part)
            if local != zones:
                return local
        return zones
    if _UK_POSTCODE.search(address.strip().upper()):
        return frozenset({"Europe/London"})
    return frozenset()
