#!/usr/bin/env python3
"""DPD parcel-tracking emails.

DPD sends mails at four stages of a parcel's life:

- "We're expecting your <X> parcel"      -> incoming, ETA not yet set
- "Your <X> parcel is on its way"        -> in transit (less common)
- "Your <X> order will be delivered today between H:MM - H:MM"
  -> out for delivery with a window
- "Great news, your <X> parcel has been delivered" -> delivered

The body always carries the tracking number formatted with spaces
("1500 0000 000 000"). We strip the spaces for the on-disk identifier
so it matches what the DPD website would show.

Like Royal Mail, we emit a `.parcel.json` for every update so the
parcels target can merge them by tracking number. The delivery
window rides on the same file (`expectedArrivalFrom`/`Until`) when
we know it - a parcel isn't a reservation, so no separate calendar
artifact is written.

The out-for-delivery mail attaches a "DPD Delivery.ics" whose LOCATION
is the delivery address. We lift the postcode from it into
`deliveryPostalCode`, which doorstep needs to look the parcel up with
DPD.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import Mail, read_message, strip_html
from timezones import localize

TRACKING_RE = re.compile(r"Your parcel:\s*(\d{4}\s\d{4}\s\d{3}\s\d{3})")
# "TODAY 9th February 2026 between 13:40 - 14:40"
WINDOW_RE = re.compile(
    r"TODAY\s+(\d{1,2})(?:st|nd|rd|th)?\s+([A-Z][a-z]+)\s+(\d{4})\s+between\s+"
    r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})",
    re.IGNORECASE,
)
# A UK postcode at the end of the address, e.g. "..., London, EX1 1AA".
POSTCODE_RE = re.compile(r"([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\s*$", re.IGNORECASE)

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


def status_from_subject(subject: str) -> str | None:
    s = subject.lower()
    if "has been delivered" in s:
        return "Delivered"
    if "will be delivered today" in s or "due for delivery between" in s:
        return "OutForDelivery"
    # Waiting at a Pickup shop counts as out for delivery, as doorstep
    # has it when it polls DPD.
    if (
        "ready for you to collect" in s
        or "is waiting for you at" in s
        or s.startswith("act now - your")
    ):
        return "OutForDelivery"
    if "missed you" in s:
        return "OrderProblem"
    if "on its way" in s:
        return "OnItsWay"
    if ("expecting your" in s and "parcel" in s) or (
        s.startswith("we'll deliver your") or "is due for delivery on" in s
    ):
        return "Scheduled"
    return None


def ics_location(ics: str) -> str | None:
    """Return the unescaped LOCATION of an iCalendar body, if any."""
    # Undo RFC 5545 line folding before looking at properties.
    unfolded = re.sub(r"\r?\n[ \t]", "", ics)
    for line in unfolded.splitlines():
        name, sep, value = line.partition(":")
        if sep and name.split(";", 1)[0].upper() == "LOCATION":
            return re.sub(r"\\([,;\\])", r"\1", value).replace("\\n", " ")
    return None


def postcode_from_attachments(mail: Mail) -> str | None:
    for attachment in mail.attachments:
        if attachment.mime_type != "text/calendar":
            continue
        location = ics_location(attachment.bytes.decode("utf-8", errors="replace"))
        m = POSTCODE_RE.search(location or "")
        if m:
            return m.group(1).upper()
    return None


def main() -> int:
    mail = read_message()
    if not mail.html or not mail.subject:
        return 0

    text = strip_html(mail.html, spaced=True)

    tracking_match = TRACKING_RE.search(text)
    if not tracking_match:
        return 0
    # Strip the spaces so the parcels target keys on a single token.
    tracking = re.sub(r"\s+", "", tracking_match.group(1))

    status = status_from_subject(mail.subject)

    parcel = {
        "@context": "https://schema.org",
        "@type": "ParcelDelivery",
        "trackingNumber": tracking,
        "provider": {"@type": "Organization", "@id": "dpd", "name": "DPD"},
    }
    if status:
        parcel["deliveryStatus"] = status
    # DPD sends in the shop's name: `IKEA <yourdelivery@dpd.co.uk>`.
    if mail.from_name and not mail.from_name.lower().startswith("dpd"):
        parcel["merchant"] = {"@type": "Organization", "name": mail.from_name}

    postcode = postcode_from_attachments(mail)
    if postcode:
        parcel["deliveryPostalCode"] = postcode

    window_start: datetime | None = None
    window_end: datetime | None = None
    if status == "OutForDelivery":
        m = WINDOW_RE.search(text)
        if m:
            day = int(m.group(1))
            month_name = m.group(2).lower()
            year = int(m.group(3))
            if month_name in MONTHS:
                month = MONTHS[month_name]
                sh, sm = (int(x) for x in m.group(4).split(":"))
                eh, em = (int(x) for x in m.group(5).split(":"))
                # dpd.co.uk only delivers within the UK.
                window_start = localize(
                    datetime(year, month, day, sh, sm), "Europe/London"
                )
                window_end = localize(
                    datetime(year, month, day, eh, em), "Europe/London"
                )
                parcel["expectedArrivalFrom"] = window_start.isoformat()
                parcel["expectedArrivalUntil"] = window_end.isoformat()

    Path(f"dpd-{tracking}.parcel.json").write_text(
        json.dumps(parcel, ensure_ascii=False), encoding="utf-8"
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
