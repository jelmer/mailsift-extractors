"""Work out which UTC offset a local time read from a mail is in.

Mail states times as wall-clock times at some place. An extractor that
knows the place passes the zones it could be in to `localize()`, which
attaches the UTC offset when they agree on one and otherwise leaves the
time floating. A floating time is better than a wrong offset, so lookups
return every candidate rather than picking the likeliest.

    from stations import station_zones
    from timezones import localize

    departure = localize(departure, station_zones("Paris Gare du Nord"))
    reservation["departureTime"] = departure.isoformat()
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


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


def words(text: str) -> tuple[str, ...]:
    """The words of a place name, for comparing it with another spelling.

    Case, accents and punctuation are dropped, so `Tromsø` and `TROMSO`
    or `Int'l` and `Intl` come out the same.
    """
    folded = unicodedata.normalize("NFKD", text.casefold().translate(_UNACCENTED))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return tuple(re.findall(r"[a-z0-9]+", folded))
