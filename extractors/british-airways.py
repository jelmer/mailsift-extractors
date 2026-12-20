#!/usr/bin/env python3
"""British Airways e-ticket receipts and time changes.

BA's e-ticket mail (BA.e-ticket@email.ba.com) carries a clean
plain-text itinerary. We don't try to extract from HTML, which is
designed for visual layout and would be fragile to scrape.

Two formats in the wild - subject prefix `BA e-ticket receipt` on
older mail and `Your e-ticket receipt` on more recent mail.

Modern format (per segment):

    British Airways booking reference: BBBBBB
    ...
    --------------
    Your Itinerary
    --------------
    ----------------------------------------------------
    BA0440: British Airways | Euro Traveller | Confirmed
    ----------------------------------------------------
    Depart: 8 Jun 2024 16:15 - Heathrow (London) - Terminal 5
    Arrive: 8 Jun 2024 18:35 - Amsterdam

Legacy format (per segment, ~2013):

    Flight number:       BA2762
    From:                Gatwick (London) Terminal N
    To:                  Amsterdam
    Depart:              16 May 2013 16:00
    Arrive:              16 May 2013 18:10
    Cabin:               Euro Traveller
    Operated by:         British Airways
    Booking status:      Confirmed

Each `BAnnnn` segment becomes one `FlightReservation` sharing the
booking reference. A receipt is sent when the booking is ticketed or
reissued, and its itinerary lists every flight on the booking, so its
legs carry `mailsift:itineraryComplete`: a reissue after a change then
cancels the flights the booking no longer has.

"Time change - BAnnnn <from> to <to> on <date> : <ref>" mails show
the changed flight before and after the change, in the columnar
layout. Only that flight is listed, so its leg replaces the old one
but doesn't carry `mailsift:itineraryComplete`; if the flight number
changed too, the old flight is emitted as cancelled.

"Confirmation of changes to Booking Reference: <ref>" mails don't
list any flights: they confirm seat requests, passport details,
membership numbers or contact details. They aren't handled.

"BA confirmation of cancellation and refund: Ref.<ref>" mails only
give the booking reference, not the flights; they are handled by
`british-airways-cancellation`.

"Your BA491 flight ... has been cancelled" mails are HTML only and
are handled by `british-airways-cancelled-flight`.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import decode_char_refs, normalize_unicode, read_message
from timezones import airport_zones, localize

BOOKING_RE = re.compile(
    r"(?:British Airways )?booking reference(?: is)?:?\s*([A-Z0-9]{5,8})",
    re.IGNORECASE,
)
TIME_CHANGE_SUBJECT_RE = re.compile(r"^Time change - BA\d{2,4} ", re.IGNORECASE)
# Modern format: `BAnnnn: <operating airline> | <cabin> | ...` header
# line, then `Depart:`/`Arrive:` lines with `date time - place`. The
# operator is `British Airways`, `BA Euroflyer` or, on a codeshare,
# the partner (`Iberia`).
SEGMENT_RE = re.compile(
    r"^(?P<no>BA\d{2,4}):\s*[^|\n]+?\s*\|\s*(?P<cabin>[^|\n]+?)\s*\|",
    re.MULTILINE,
)
DEPART_RE = re.compile(
    r"^Depart:\s+(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+(\d{1,2}:\d{2})\s*-\s*(.+?)\s*$",
    re.MULTILINE,
)
ARRIVE_RE = re.compile(
    r"^Arrive:\s+(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+(\d{1,2}:\d{2})\s*-\s*(.+?)\s*$",
    re.MULTILINE,
)

# Legacy format: label/value pairs. Values are padded with spaces to
# align the column, then trimmed. `From:`/`To:` carry the airport
# phrase directly; `Depart:`/`Arrive:` carry the same
# `date time` split as the modern format but without the trailing
# ` - place` (which appears on `From:`/`To:` instead).
LEGACY_FLIGHT_RE = re.compile(r"^Flight number:\s+(BA\d{2,4})\s*$", re.MULTILINE)
LEGACY_FROM_RE = re.compile(r"^From:\s+(.+?)\s*$", re.MULTILINE)
LEGACY_TO_RE = re.compile(r"^To:\s+(.+?)\s*$", re.MULTILINE)
LEGACY_DEPART_RE = re.compile(
    r"^Depart:\s+(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+(\d{1,2}:\d{2})\s*$",
    re.MULTILINE,
)
LEGACY_ARRIVE_RE = re.compile(
    r"^Arrive:\s+(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+(\d{1,2}:\d{2})\s*$",
    re.MULTILINE,
)
LEGACY_CABIN_RE = re.compile(r"^Cabin:\s+(.+?)\s*$", re.MULTILINE)

# 2016-era columnar format: `BAnnnn` alone on a line, then the
# airline+cabin, then two blocks of `date / time / place [/ terminal]`
# for depart and arrive. Each field is on its own line.
COLUMNAR_FLIGHT_RE = re.compile(r"^(BA\d{2,4})\s*$", re.MULTILINE)
_DATE_RE = re.compile(r"^\d{1,2}\s+[A-Za-z]{3}\s+\d{4}\s*$")
_TIME_RE = re.compile(r"^\d{1,2}:\d{2}\s*$")


def parse_naive_dt(date_str: str, time_str: str) -> datetime:
    return datetime.strptime(f"{date_str} {time_str}", "%d %b %Y %H:%M")


def airport_from_phrase(phrase: str) -> dict:
    """Turn a BA airport phrase into an Airport object.

    Modern format uses ` - ` to separate the terminal:
        `Heathrow (London) - Terminal 5`
    Legacy format inlines it after the parenthesised city:
        `Gatwick (London) Terminal N`
    Plain form (no city, no terminal) also works:
        `Amsterdam`
    """
    text = phrase.strip()
    terminal = None
    if " - " in text:
        text, terminal = text.split(" - ", 1)
        terminal = terminal.strip()
    name = text.strip()
    address = None
    # Split off `(city)` and anything trailing it (the legacy
    # `Terminal N` after the paren).
    m = re.match(r"^(.+?)\s*\(([^)]+)\)\s*(.*)$", name)
    if m:
        name = m.group(1).strip()
        address = m.group(2).strip()
        trailing = m.group(3).strip()
        if trailing and not terminal:
            terminal = trailing
    out: dict = {"@type": "Airport", "name": name}
    if address:
        out["address"] = address
    if terminal:
        out["alternateName"] = terminal
    return out


def airport_zone(airport: dict) -> frozenset[str]:
    """The zones of an airport from `airport_from_phrase`."""
    name = airport["name"]
    city = airport.get("address")
    if city is None:
        return airport_zones(name=name)
    # The airport's name alone may be another place's ("City"), so it
    # has to match together with the city.
    return airport_zones(name=f"{name} {city}") or airport_zones(name=city)


def parse_modern_segments(text: str) -> list[tuple]:
    """Return `(flight_no, dep_dt, arr_dt, dep_phrase, arr_phrase, cabin)`
    per segment for the modern itinerary layout, or `[]` if this text
    doesn't match.
    """
    headers = list(SEGMENT_RE.finditer(text))
    out = []
    for index, header in enumerate(headers):
        flight_no = header.group("no")  # e.g. "BA0440"
        cabin = header.group("cabin").strip() or None
        block_start = header.end()
        block_end = (
            headers[index + 1].start() if index + 1 < len(headers) else len(text)
        )
        block = text[block_start:block_end]
        dep_match = DEPART_RE.search(block)
        arr_match = ARRIVE_RE.search(block)
        if not dep_match or not arr_match:
            raise ValueError(f"{flight_no}: no Depart:/Arrive: lines")
        dep_dt = parse_naive_dt(dep_match.group(1), dep_match.group(2))
        arr_dt = parse_naive_dt(arr_match.group(1), arr_match.group(2))
        out.append(
            (flight_no, dep_dt, arr_dt, dep_match.group(3), arr_match.group(3), cabin)
        )
    return out


def parse_columnar_segments(text: str) -> list[tuple]:
    """Return the same tuple as `parse_modern_segments`, for the
    mid-2010s columnar layout.

    Each segment starts with `BAnnnn` alone on a line, followed by
    the airline/cabin banner and then two `date / time / place [ /
    terminal ]` blocks (depart, arrive). Airports may carry a
    terminal on the next line; we glue it back with ` - ` so
    `airport_from_phrase` handles it via its modern branch.
    """
    headers = list(COLUMNAR_FLIGHT_RE.finditer(text))
    out = []
    for index, header in enumerate(headers):
        flight_no = header.group(1)
        block_start = header.end()
        block_end = (
            headers[index + 1].start() if index + 1 < len(headers) else len(text)
        )
        block = text[block_start:block_end]
        # Break the itinerary at the first "Passenger" heading so we
        # don't accidentally slurp baggage-charges tables that
        # mention the flight number again below.
        for cut in ("\nPassenger", "\nChecked baggage", "\nHand baggage"):
            i = block.find(cut)
            if i >= 0:
                block = block[:i]
                break
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        # The airline/cabin/status banner sits on the first non-empty
        # line, shaped `British Airways | <cabin> | <status>`.
        cabin: str | None = None
        if lines and "|" in lines[0]:
            parts = [p.strip() for p in lines[0].split("|")]
            if len(parts) >= 2 and parts[1]:
                cabin = parts[1]
        # Extract the two date/time/place/[terminal] blocks in order.
        legs: list[tuple[str, str, str]] = []
        i = 0
        while i < len(lines) and len(legs) < 2:
            if not _DATE_RE.match(lines[i]):
                i += 1
                continue
            if i + 2 >= len(lines) or not _TIME_RE.match(lines[i + 1]):
                i += 1
                continue
            date_str = lines[i]
            time_str = lines[i + 1]
            place = lines[i + 2]
            consumed = 3
            # An optional terminal line follows the place on some
            # airports. Recognise it by the "Terminal N" shape.
            if (
                i + 3 < len(lines)
                and lines[i + 3].lower().startswith("terminal ")
                and not _DATE_RE.match(lines[i + 3])
            ):
                place = f"{place} - {lines[i + 3]}"
                consumed = 4
            legs.append((date_str, time_str, place))
            i += consumed
        if len(legs) < 2:
            raise ValueError(f"{flight_no}: no departure and arrival")
        dep_dt = parse_naive_dt(legs[0][0], legs[0][1])
        arr_dt = parse_naive_dt(legs[1][0], legs[1][1])
        out.append((flight_no, dep_dt, arr_dt, legs[0][2], legs[1][2], cabin))
    return out


def parse_legacy_segments(text: str) -> list[tuple]:
    """Return the same tuple as `parse_modern_segments`, for the ~2013
    label/value layout.

    Segments are delimited by `Flight number:` headers. The four
    label lines that make up a segment (`From:`, `To:`, `Depart:`,
    `Arrive:`) appear in a fixed order within that block; the block
    ends at the next `Flight number:` or the end of the itinerary
    section.
    """
    headers = list(LEGACY_FLIGHT_RE.finditer(text))
    out = []
    for index, header in enumerate(headers):
        flight_no = header.group(1)
        block_start = header.end()
        block_end = (
            headers[index + 1].start() if index + 1 < len(headers) else len(text)
        )
        block = text[block_start:block_end]
        from_m = LEGACY_FROM_RE.search(block)
        to_m = LEGACY_TO_RE.search(block)
        dep_m = LEGACY_DEPART_RE.search(block)
        arr_m = LEGACY_ARRIVE_RE.search(block)
        if not (from_m and to_m and dep_m and arr_m):
            raise ValueError(f"{flight_no}: no From:/To:/Depart:/Arrive: lines")
        dep_dt = parse_naive_dt(dep_m.group(1), dep_m.group(2))
        arr_dt = parse_naive_dt(arr_m.group(1), arr_m.group(2))
        cabin_m = LEGACY_CABIN_RE.search(block)
        cabin = cabin_m.group(1).strip() if cabin_m else None
        out.append((flight_no, dep_dt, arr_dt, from_m.group(1), to_m.group(1), cabin))
    return out


def reservation_for(booking_code: str, segment: tuple) -> dict:
    """Turn a parsed segment into a `FlightReservation`."""
    flight_no, dep_dt, arr_dt, dep_phrase, arr_phrase, cabin = segment
    dep_airport = airport_from_phrase(dep_phrase)
    arr_airport = airport_from_phrase(arr_phrase)
    flight: dict = {
        "@type": "Flight",
        "flightNumber": flight_no[2:].lstrip("0") or "0",
        "airline": {
            "@type": "Airline",
            "iataCode": "BA",
            "name": "British Airways",
        },
        "departureAirport": dep_airport,
        "arrivalAirport": arr_airport,
        "departureTime": localize(dep_dt, airport_zone(dep_airport)).isoformat(),
        "arrivalTime": localize(arr_dt, airport_zone(arr_airport)).isoformat(),
    }
    if cabin:
        flight["pending:cabinClass"] = cabin
        context: str | dict = {
            "@vocab": "https://schema.org/",
            "pending": "https://pending.schema.org/",
        }
    else:
        context = "https://schema.org"
    return {
        "@context": context,
        "@type": "FlightReservation",
        "reservationNumber": booking_code,
        "reservationFor": flight,
    }


def write_reservation(booking_code: str, flight_no: str, reservation: dict) -> None:
    Path(f"ba-{booking_code}-{flight_no}.reservation.json").write_text(
        json.dumps(reservation, ensure_ascii=False), encoding="utf-8"
    )


def extract_time_change(text: str, booking_code: str) -> int:
    """Emit the flight a time change moved.

    The mail only shows the one flight, so its leg doesn't carry
    `mailsift:itineraryComplete`.
    """
    old_pos = text.find("Your old flight details")
    new_pos = text.find("Your new flight details")
    if old_pos < 0 or new_pos < old_pos:
        raise ValueError(f"{booking_code}: no old and new flight details")
    segments = parse_columnar_segments(text[new_pos:])
    if len(segments) != 2:
        raise ValueError(f"{booking_code}: {len(segments)} flights, expected 2")
    old, new = segments
    if old[0] != new[0]:
        cancelled = reservation_for(booking_code, old)
        cancelled["reservationStatus"] = "ReservationCancelled"
        write_reservation(booking_code, old[0], cancelled)
    write_reservation(booking_code, new[0], reservation_for(booking_code, new))
    return 0


def extract(mail) -> int:
    """Walk `mail`'s itinerary and emit one reservation per flight."""
    if not mail.text:
        raise ValueError("no text part")
    # The 2015 text parts carry HTML references (`(London)&nbsp;- Terminal
    # 5`), so decode them; the resulting non-breaking space becomes an
    # ordinary one for the ` - ` split.
    text = normalize_unicode(decode_char_refs(mail.text))

    booking_match = BOOKING_RE.search(text)
    if not booking_match:
        raise ValueError("no booking reference")
    booking_code = booking_match.group(1)

    if TIME_CHANGE_SUBJECT_RE.match(mail.subject or ""):
        return extract_time_change(text, booking_code)

    segments = (
        parse_modern_segments(text)
        or parse_columnar_segments(text)
        or parse_legacy_segments(text)
    )
    if not segments:
        raise ValueError(f"{booking_code}: no flights in the itinerary")

    for segment in segments:
        reservation = reservation_for(booking_code, segment)
        # The receipt's itinerary lists every flight on the booking.
        reservation["mailsift:itineraryComplete"] = True
        write_reservation(booking_code, segment[0], reservation)
    return 0


def main() -> int:
    return extract(read_message())


if __name__ == "__main__":
    sys.exit(main())
