#!/usr/bin/env python3
"""Booking.com hotel reservation confirmations.

These don't carry schema.org markup, but their HTML is consistent
enough across years to scrape directly. We pull confirmation number,
check-in / check-out date+time, location, and hotel name (from
subject), and emit a single `LodgingReservation` for the stay. The
`reservationNumber` is the bare booking number, as printed in the mail
and in the schema.org markup schema-ld files, so the two agree.

"Booking cancelled for <hotel>" mails list the same booking number,
hotel, address and dates, so they emit the same reservation with
`reservationStatus: ReservationCancelled`, which replaces the booked
one. Older cancellations that carry schema.org markup are left to the
schema-ld extractor, which filed their confirmations too.

"Your updated booking at <hotel>" mails, sent after the dates change,
repeat the full confirmation with the new dates, so they emit the same
reservation and replace the original. As with cancellations, those
with schema.org markup are left to schema-ld.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message, strip_html
from timezones import address_zones, localize

SUBJECT_HOTEL_RE = re.compile(
    r"(?:Thanks!?|booking)\s*Your booking is confirmed at\s+(.+)$", re.IGNORECASE
)
SUBJECT_HOTEL_RE_LOOSE = re.compile(
    r"confirmed at\s+(.+?)(?:$|\s*\(from)", re.IGNORECASE
)

# Booking.com label the reservation number a few ways: `Confirmation:
# NNN` on older mails, `Confirmation number: NNN` on the newer body,
# and `Booking number NNN` in the itinerary block. All refer to the
# same digits, so any of them will do.
CONFIRMATION_RE = re.compile(
    r"(?:Confirmation(?:\s+number)?|Booking\s+number)\s*:?\s*(\d+)",
    re.IGNORECASE,
)
# Some 2019-2021 mails don't print the number at all; it's still the
# first part of the property's `mailto:NNN-xxxx@property.booking.com`.
PROPERTY_MAILTO_RE = re.compile(r'mailto:(\d+)-[^@"]*@property\.booking\.com"')

# Booking.com renders dates a few ways across years and locales. We hand
# the leading-day-of-week chunk to strptime, trying each format in turn.
DATE_FORMATS = [
    "%A, %d %B %Y",  # "Friday, 27 December 2024"
    "%A, %B %d, %Y",  # "Saturday, July 20, 2024"
    "%A %d %B %Y",  # "Tuesday 23 July 2024"
    "%a %d %b %Y",  # "Tue 23 Jul 2024"
]

CHECKIN_RE = re.compile(
    r"Check-in\s+([A-Z][a-z]+(?:,)?\s+(?:[A-Z][a-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Z][a-z]+\s+\d{4}))"
    r"\s*\((?:from\s+)?(\d{1,2}:\d{2})",
)
CHECKOUT_RE = re.compile(
    r"Check-out\s+([A-Z][a-z]+(?:,)?\s+(?:[A-Z][a-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Z][a-z]+\s+\d{4}))"
    r"\s*\((?:until\s+)?(\d{1,2}:\d{2})",
)
LOCATION_RE = re.compile(r"Location\s+([^P]+?)\s+Phone\b", re.DOTALL)
CANCELLED_SUBJECT_RE = re.compile(r"^Booking cancel+ed for\s+(.+?)\s*$", re.IGNORECASE)
UPDATED_SUBJECT_RE = re.compile(r"^Your updated booking at\s+(.+?)\s*$", re.IGNORECASE)


def parse_date(s: str) -> datetime | None:
    s = s.strip().replace(",", " ").replace("  ", " ").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt.replace(",", "").replace("  ", " "))
        except ValueError:
            continue
    return None


def parse_check(text: str, regex: re.Pattern[str]) -> datetime | None:
    m = regex.search(text)
    if not m:
        return None
    date_str, time_str = m.group(1), m.group(2)
    date = parse_date(date_str)
    if date is None:
        return None
    hh, mm = (int(x) for x in time_str.split(":"))
    return date.replace(hour=hh, minute=mm)


def hotel_from_subject(subject: str | None) -> str | None:
    if not subject:
        return None
    subject = subject.strip()
    m = SUBJECT_HOTEL_RE.search(subject)
    if m:
        return m.group(1).strip()
    m = SUBJECT_HOTEL_RE_LOOSE.search(subject)
    if m:
        return m.group(1).strip()
    return None


def value_after(lines: list[str], label: str) -> str | None:
    try:
        return lines[lines.index(label) + 1]
    except (ValueError, IndexError):
        return None


def cancelled_stay(mail, hotel: str) -> dict:
    """The reservation a "Booking cancelled for <hotel>" mail describes.

    The body lists the hotel name on its own line, its address on the
    next, and `Check-in` / `Thursday 5 November 2026` without a time.
    """
    lines = [
        line.strip()
        for line in strip_html(mail.html, block_tags=True).splitlines()
        if line.strip()
    ]
    number_m = CONFIRMATION_RE.search("\n".join(lines))
    if not number_m:
        raise ValueError(f"cancellation for {hotel!r} has no booking number")
    checkin = parse_date(value_after(lines, "Check-in") or "")
    checkout = parse_date(value_after(lines, "Check-out") or "")
    if checkin is None:
        raise ValueError(f"cancellation for {hotel!r} has no check-in date")
    reservation: dict = {
        "@context": "https://schema.org",
        "@type": "LodgingReservation",
        "reservationStatus": "ReservationCancelled",
        "reservationNumber": number_m.group(1),
        "checkinTime": checkin.strftime("%Y-%m-%d"),
        "reservationFor": {"@type": "LodgingBusiness", "name": hotel},
    }
    if checkout is not None:
        reservation["checkoutTime"] = checkout.strftime("%Y-%m-%d")
    address = value_after(lines, hotel)
    if address and address != "CANCELLED":
        reservation["reservationFor"]["address"] = address
    return reservation


def has_reservation_markup(mail) -> bool:
    return any("Reservation" in str(item.get("@type", "")) for item in mail.ld_json)


def main() -> int:
    mail = read_message()
    if not mail.html:
        return 0

    cancelled_m = CANCELLED_SUBJECT_RE.match((mail.subject or "").strip())
    if cancelled_m:
        if has_reservation_markup(mail):
            return 0
        cancelled = cancelled_stay(mail, cancelled_m.group(1))
        Path(
            f"booking-com-{cancelled['reservationNumber']}.reservation.json"
        ).write_text(json.dumps(cancelled, ensure_ascii=False), encoding="utf-8")
        return 0

    updated_m = UPDATED_SUBJECT_RE.match((mail.subject or "").strip())
    if updated_m and has_reservation_markup(mail):
        return 0

    text = strip_html(mail.html, spaced=True)

    confirmation = None
    m = CONFIRMATION_RE.search(text) or PROPERTY_MAILTO_RE.search(mail.html)
    if m:
        confirmation = m.group(1)

    checkin = parse_check(text, CHECKIN_RE)
    checkout = parse_check(text, CHECKOUT_RE)
    if checkin is None or checkout is None:
        return 0

    if updated_m:
        hotel = updated_m.group(1)
    else:
        hotel = hotel_from_subject(mail.subject) or "Hotel"

    location = None
    m = LOCATION_RE.search(text)
    if m:
        location = re.sub(r"\s+", " ", m.group(1)).strip()
    elif updated_m:
        # No "Location" label here; the address follows the hotel name.
        lines = [
            line.strip()
            for line in strip_html(mail.html, block_tags=True).splitlines()
            if line.strip()
        ]
        location = value_after(lines, hotel)

    zones = address_zones(location)
    reservation: dict = {
        "@context": "https://schema.org",
        "@type": "LodgingReservation",
        "checkinTime": localize(checkin, zones).isoformat(),
        "checkoutTime": localize(checkout, zones).isoformat(),
        "reservationFor": {
            "@type": "LodgingBusiness",
            "name": hotel,
        },
    }
    if confirmation:
        reservation["reservationNumber"] = confirmation
    if location:
        reservation["reservationFor"]["address"] = location

    slug_basis = confirmation or hotel
    slug = re.sub(r"[^A-Za-z0-9_.+-]+", "-", slug_basis).strip("-") or "booking"
    Path(f"booking-com-{slug}.reservation.json").write_text(
        json.dumps(reservation, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
