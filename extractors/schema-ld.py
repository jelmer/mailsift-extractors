#!/usr/bin/env python3
"""Generic schema.org ld+json reservation extractor.

The HTML body of many reservation confirmations carries a
`<script type="application/ld+json">` block describing the booking in
schema.org form. We dump every block we recognise as a reservation -
the Rust side handles the conversion to iCalendar.

Recognised types match the converter in src/targets/reservation.rs:
FlightReservation, TrainReservation, BusReservation,
LodgingReservation, EventReservation, FoodEstablishmentReservation.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message
from timezones import address_zones, airport_zones, localize

SUPPORTED_TYPES = {
    "FlightReservation",
    "TrainReservation",
    "BusReservation",
    "LodgingReservation",
    "EventReservation",
    "FoodEstablishmentReservation",
}

SLUG_RE = re.compile(r"[^A-Za-z0-9_.+-]+")

# Value looks like a date-time (as opposed to a bare Date) when it
# carries a time component after the day. Bare dates are left untouched
# so a genuinely date-typed field (schema.org Date, e.g. a `birthDate`)
# doesn't get promoted to a spurious midnight timestamp.
_HAS_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
# tebi.co serialises its date-times as the Kotlin object's toString:
# `InstantLocalizable(instant=2026-03-12T18:00:00Z,
# timeZone=Europe/Amsterdam, style=ShortDateTime)`.
_INSTANT_LOCALIZABLE_RE = re.compile(
    r"^InstantLocalizable\(instant=([^,]+), timeZone=([^,]+),"
)
# schema.org Text fields that some vendors (Flix) send as JSON numbers.
TEXT_FIELDS = {"reservationNumber", "reservationId", "ticketNumber"}


def canonical_datetime(value: str) -> str:
    """Return `value` as a canonical ISO-8601 string, or unchanged.

    Handles the non-canonical shapes vendors emit (space separator,
    offset without a colon, trailing `Z`). If `value` isn't a
    recognisable date-time it is returned untouched so genuinely odd
    strings still surface to the converter rather than being swallowed.
    """
    if m := _INSTANT_LOCALIZABLE_RE.match(value):
        instant = datetime.fromisoformat(m.group(1))
        return instant.astimezone(ZoneInfo(m.group(2))).isoformat()
    if not _HAS_TIME_RE.match(value):
        return value
    candidate = value
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return value
    return parsed.isoformat()


def normalise(obj: Any) -> Any:
    """Recursively canonicalise any string that looks like a date-time.

    Numeric values of `TEXT_FIELDS` become strings along the way.

    Key-driven normalisation (a fixed set of DateTime-typed field names)
    misses vendors that put a full timestamp in a schema.org `Date`
    field like `startDate` or `endDate`. Value-driven normalisation
    catches those without needing a list per vendor: bare Dates fail
    the time-component check in `canonical_datetime` and pass through
    untouched.
    """
    if isinstance(obj, dict):
        return {
            k: str(v) if k in TEXT_FIELDS and isinstance(v, int) else normalise(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [normalise(v) for v in obj]
    if isinstance(obj, str):
        return canonical_datetime(obj)
    return obj


def place_zones(place: Any) -> frozenset[str]:
    """The zones a schema.org Place could be in, going by its own data."""
    if not isinstance(place, dict):
        return frozenset()
    if type_of(place) == "Airport":
        code = place.get("iataCode")
        name = place.get("name")
        zones = airport_zones(
            code if isinstance(code, str) else None,
            name=name if isinstance(name, str) else None,
        )
        if zones:
            return zones
    address = place.get("address")
    if isinstance(address, str | dict):
        return address_zones(address)
    return frozenset()


def localized(value: Any, zones: frozenset[str]) -> Any:
    """Give a canonical date-time that has no offset the one `zones` agree on.

    Anything else, including a date-time that already has an offset,
    comes back as it is.
    """
    if not isinstance(value, str) or not _HAS_TIME_RE.match(value):
        return value
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        # Not a date-time after all; canonical_datetime() left it alone too.
        return value
    if parsed.tzinfo is not None:
        return value
    return localize(parsed, zones).isoformat()


# The places, on a reservation's `reservationFor`, that each of its
# times is local to.
_DEPARTURE_PLACES = ("departureAirport", "departureStation", "departureBusStop")
_ARRIVAL_PLACES = ("arrivalAirport", "arrivalStation", "arrivalBusStop")
_TRIP_TIMES = {
    "departureTime": _DEPARTURE_PLACES,
    "boardingTime": _DEPARTURE_PLACES,
    "arrivalTime": _ARRIVAL_PLACES,
}
# Times that are local to where the stay, meal or event is.
_VENUE_TIMES = ("checkinTime", "checkoutTime", "startTime", "endTime")
_EVENT_TIMES = ("startDate", "endDate", "doorTime")


def localise(reservation: dict[str, Any]) -> None:
    """Work out the offset of the reservation's times that lack one.

    The markup says where things happen (an airport, the address of a
    hotel or venue) more often than it says which zone its times are
    in. Times whose place is missing, or doesn't settle the offset,
    stay floating, as do those that aren't tied to a place
    (`bookingTime`, `modifiedTime`).
    """
    subject = reservation.get("reservationFor")
    if not isinstance(subject, dict):
        return
    for key, places in _TRIP_TIMES.items():
        if key in subject:
            zones = frozenset().union(
                *(place_zones(subject.get(place)) for place in places)
            )
            subject[key] = localized(subject[key], zones)
    venue = place_zones(subject) or place_zones(subject.get("location"))
    for key in _VENUE_TIMES:
        if key in reservation:
            reservation[key] = localized(reservation[key], venue)
    for key in _EVENT_TIMES:
        if key in subject:
            subject[key] = localized(subject[key], venue)


def walk_objects(obj: Any) -> Iterable[dict[str, Any]]:
    """Yield every dict found anywhere in `obj` (depth-first)."""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk_objects(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk_objects(v)


def slugify(value: str, fallback: str) -> str:
    cleaned = SLUG_RE.sub("-", value).strip("-")
    return cleaned or fallback


def flatten(blocks: Iterable[Any]) -> Iterable[dict[str, Any]]:
    """Yield individual reservation-ish dicts from a list of ld+json blocks.

    ld+json blocks come in a few shapes: a single object, an array of
    objects, or a wrapper with a `@graph` array.
    """
    for block in blocks:
        if isinstance(block, list):
            yield from flatten(block)
        elif isinstance(block, dict):
            if "@graph" in block and isinstance(block["@graph"], list):
                yield from flatten(block["@graph"])
            else:
                yield block


def type_of(obj: dict[str, Any]) -> str | None:
    t = obj.get("@type")
    if isinstance(t, list):
        return t[0] if t else None
    return t


def emit_subscriptions(blocks: Iterable[Any]) -> None:
    """Walk every dict and emit a `.subscription.json` for each one
    carrying a `subscriptionDuration` field.

    Schema.org typically nests this inside `Order.acceptedOffer.Offer`
    (or similar), so walking the whole tree is simpler than chasing
    every container shape.
    """
    seen: set[str] = set()
    index = 0
    for obj in walk_objects(blocks):
        duration = obj.get("subscriptionDuration")
        if not isinstance(duration, str) or not duration:
            continue

        provider = obj.get("provider")
        provider_name = provider.get("name") if isinstance(provider, dict) else provider
        name = obj.get("name") or provider_name or str(index)
        if not isinstance(name, str):
            name = str(name)

        slug = slugify(name, fallback=f"subscription-{index}")
        if slug in seen:
            # Same subscription identified twice in one message - skip
            # the duplicate rather than file two records under the
            # same slug.
            continue
        seen.add(slug)
        out = Path(f"{slug}.subscription.json")
        out.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        index += 1


# Shorter references would match too much by accident ("1", "AB").
MIN_REFERENCE_LENGTH = 5


def ticket_extension(attachment) -> str | None:
    name = (attachment.filename or "").lower()
    if attachment.mime_type == "application/vnd.apple.pkpass" or name.endswith(
        ".pkpass"
    ):
        return "pkpass"
    if attachment.looks_like_pdf():
        return "pdf"
    return None


def emit_tickets(mail, references: dict[str, str]) -> None:
    """File attachments that are tickets for the reservations just written.

    The markup itself never carries the ticket, but vendors often attach
    it, and name it after the booking (Flix: `Boarding-Pass-<from>-<to>-
    <booking>.pdf`). Only a PDF or Wallet pass whose filename contains a
    booking reference counts, which keeps receipts and terms and
    conditions out.
    """
    written = 0
    for attachment in mail.attachments:
        ext = ticket_extension(attachment)
        if ext is None:
            continue
        name = (attachment.filename or "").lower()
        slug = next(
            (
                slug
                for reference, slug in references.items()
                if len(reference) >= MIN_REFERENCE_LENGTH and reference.lower() in name
            ),
            None,
        )
        if slug is None:
            continue
        suffix = f"-{written}" if written else ""
        Path(f"{slug}-ticket{suffix}.ticket.{ext}").write_bytes(attachment.bytes)
        written += 1


def main() -> int:
    mail = read_message()
    if not mail.ld_json:
        return 0

    index = 0
    references: dict[str, str] = {}
    for obj in flatten(mail.ld_json):
        if not isinstance(obj, dict):
            continue
        if type_of(obj) not in SUPPORTED_TYPES:
            continue

        identifier = (
            obj.get("reservationNumber")
            or obj.get("reservationId")
            or obj.get("identifier")
            or str(index)
        )
        slug = slugify(str(identifier), fallback=f"reservation-{index}")
        out = Path(f"{slug}.reservation.json")
        suffix = 0
        while out.exists():
            suffix += 1
            out = Path(f"{slug}-{suffix}.reservation.json")
        reservation = normalise(obj)
        localise(reservation)
        out.write_text(
            json.dumps(reservation, ensure_ascii=False),
            encoding="utf-8",
        )
        references.setdefault(str(identifier), slug)
        index += 1

    emit_tickets(mail, references)
    emit_subscriptions(mail.ld_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
