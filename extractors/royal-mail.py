#!/usr/bin/env python3
"""Royal Mail parcel-tracking emails.

Royal Mail sends four mails as a parcel progresses:

- "Your Royal Mail parcel is on its way" -> in transit
- "Your Royal Mail parcel is due to be delivered" -> scheduled
- "Your Royal Mail parcel is due to be delivered today" -> out for
  delivery with a time window
- "Your Royal Mail parcel has been delivered ..." -> delivered

Each mail carries the 13-character tracking number ([A-Z]{2}\\d{9,11}[A-Z]{2})
near the bottom. The "due to be delivered today" mail additionally has a
human-readable date and time window in the body.

Parcels you send produce two more kinds of mail, both filed as
outgoing (`mailsift:direction`):

- "Your parcel has been dropped off at a parcel locker" -> in transit
- "Your Royal Mail Collection - Confirmation" -> scheduled, and
  "... - Update" -> collected (in transit) or a failed collection
  (problem). These list every item in the collection, so one mail can
  produce several parcels.

Emits a `.parcel.json` for every status update, so the parcels target
can merge them into a single record per tracking number. When a time
window is present, it rides on the same file - a parcel isn't a
reservation, so no separate calendar artifact is written.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message, strip_html
from timezones import localize

TRACKING_RE = re.compile(r"\b([A-Z]{2}\d{9,11}[A-Z]{2})\b")
DATE_RE = re.compile(
    r"Today,?\s*([A-Z][a-z]+),?\s*(\d{1,2})\s+([A-Z][a-z]+)\s+(\d{4})",
    re.IGNORECASE,
)
WINDOW_RE = re.compile(
    r"estimated between:?\s*(\d{1,2}(?::\d{2})?(?:am|pm))\s+and\s+(\d{1,2}(?::\d{2})?(?:am|pm))",
    re.IGNORECASE,
)

MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


def parse_clock(s: str) -> tuple[int, int]:
    """Parse '11am' / '12:30pm' style time."""
    m = re.match(r"(\d{1,2})(?::(\d{2}))?(am|pm)", s, re.IGNORECASE)
    if not m:
        raise ValueError(f"bad time {s!r}")
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    suffix = m.group(3).lower()
    if suffix == "pm" and hour != 12:
        hour += 12
    elif suffix == "am" and hour == 12:
        hour = 0
    return hour, minute


# `Your Royal Mail parcel from <sender> is on its way`, `Your parcel
# from <sender> has been delivered. How did we do?`
SENDER_RE = re.compile(
    r"^Your (?:Royal Mail )?parcel from (?P<sender>.+?) (?:is|has|will)\b",
    re.IGNORECASE,
)


def status_from_subject(subject: str) -> str | None:
    s = subject.lower()
    # Check "due to be delivered today" before any "delivered ..." match -
    # "delivered today" otherwise looks like "delivered to..." and gets
    # misclassified.
    if "due to be delivered today" in s:
        return "OutForDelivery"
    if "due to be delivered" in s:
        return "Scheduled"
    if "has been delivered" in s or "delivered to your" in s:
        return "Delivered"
    if "on its way" in s:
        return "OnItsWay"
    return None


DROPPED_OFF_RE = re.compile(r"^Your parcel has been dropped off\b", re.IGNORECASE)
COLLECTION_RE = re.compile(r"^Your Royal Mail Collection\b", re.IGNORECASE)
# Body phrases of the collection mails, with the status each implies.
COLLECTION_STATUSES = [
    ("thank you for your collection request", "Scheduled"),
    ("successfully completed your collection", "OnItsWay"),
    ("unable to fulfil your collection", "OrderProblem"),
]


def collection_status(text: str) -> str | None:
    low = text.lower()
    for phrase, status in COLLECTION_STATUSES:
        if phrase in low:
            return status
    return None


def write_outgoing(tracking: str, status: str | None) -> None:
    parcel: dict = {
        "@context": "https://schema.org",
        "@type": "ParcelDelivery",
        "trackingNumber": tracking,
        "provider": {
            "@type": "Organization",
            "@id": "royal-mail",
            "name": "Royal Mail",
        },
    }
    if status:
        parcel["deliveryStatus"] = status
    parcel["mailsift:direction"] = "outgoing"
    Path(f"royalmail-{tracking}.parcel.json").write_text(
        json.dumps(parcel, ensure_ascii=False), encoding="utf-8"
    )


def main() -> int:
    mail = read_message()
    if not mail.html or not mail.subject:
        return 0

    text = strip_html(mail.html, spaced=True)

    subject = mail.subject.strip()
    if COLLECTION_RE.match(subject):
        status = collection_status(text)
        # dict.fromkeys drops repeats but keeps the order.
        for tracking in dict.fromkeys(TRACKING_RE.findall(text)):
            write_outgoing(tracking, status)
        return 0
    if DROPPED_OFF_RE.match(subject):
        dropped_m = TRACKING_RE.search(text)
        if dropped_m:
            write_outgoing(dropped_m.group(1), "OnItsWay")
        return 0

    tracking_match = TRACKING_RE.search(text)
    if not tracking_match:
        return 0
    tracking = tracking_match.group(1)

    status = status_from_subject(mail.subject)

    parcel = {
        "@context": "https://schema.org",
        "@type": "ParcelDelivery",
        "trackingNumber": tracking,
        "provider": {
            "@type": "Organization",
            "@id": "royal-mail",
            "name": "Royal Mail",
        },
    }
    if status:
        parcel["deliveryStatus"] = status
    sender_m = SENDER_RE.match(mail.subject.strip())
    if sender_m:
        parcel["merchant"] = {
            "@type": "Organization",
            "name": sender_m.group("sender").strip(),
        }

    # If this is the "out for delivery today" mail, pull the window and
    # add it to the parcel record and also emit a calendar event.
    window_start: datetime | None = None
    window_end: datetime | None = None
    if status == "OutForDelivery":
        date_m = DATE_RE.search(text)
        window_m = WINDOW_RE.search(text)
        if date_m and window_m:
            day = int(date_m.group(2))
            month_name = date_m.group(3).lower()
            year = int(date_m.group(4))
            if month_name in MONTHS:
                month = MONTHS[month_name]
                sh, sm = parse_clock(window_m.group(1))
                eh, em = parse_clock(window_m.group(2))
                window_start = localize(
                    datetime(year, month, day, sh, sm), "Europe/London"
                )
                window_end = localize(
                    datetime(year, month, day, eh, em), "Europe/London"
                )
                parcel["expectedArrivalFrom"] = window_start.isoformat()
                parcel["expectedArrivalUntil"] = window_end.isoformat()

    Path(f"royalmail-{tracking}.parcel.json").write_text(
        json.dumps(parcel, ensure_ascii=False), encoding="utf-8"
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
