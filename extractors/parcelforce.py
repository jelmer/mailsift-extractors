#!/usr/bin/env python3
"""Parcelforce delivery-notification emails.

Parcelforce sends "Your parcel delivery" mails from
Notifications@parcelforce.co.uk shortly before the delivery window. The
plain-text rendering of the body is essentially one paragraph:

    Your parcel <id> from <merchant> is due to be delivered by <driver>
    of Parcelforce today between <HH:MM> and <HH:MM>.

The id is the JD-prefixed Royal Mail / Parcelforce shared tracking
number (variable length, leading "JD"). We treat any matching mail as
out-for-delivery and emit a parcel record with the delivery window
on it (`expectedArrivalFrom`/`Until`). A parcel isn't a reservation,
so no separate calendar artifact is written.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message, strip_html
from timezones import localize

# JD-prefixed tracking number, alphanumeric tail.
TRACKING_RE = re.compile(r"\b(JD[A-Z0-9]{5,18})\b")
DELIVERY_RE = re.compile(
    r"Your\s+parcel\s+(?P<tracking>JD[A-Z0-9]{5,18})\s+from\s+(?P<merchant>.+?)\s+"
    r"is\s+due\s+to\s+be\s+delivered\b.*?between\s+(?P<start>\d{1,2}:\d{2})\s+"
    r"and\s+(?P<end>\d{1,2}:\d{2})",
    re.IGNORECASE | re.DOTALL,
)


def main() -> int:
    mail = read_message()
    if not mail.html and not mail.text:
        return 0
    text = strip_html(mail.html, spaced=True) if mail.html else mail.text or ""

    m = DELIVERY_RE.search(text)
    if not m:
        # Fall back to picking up just the tracking number for any
        # other Parcelforce notification we haven't profiled yet.
        t = TRACKING_RE.search(text)
        if not t:
            return 0
        parcel = {
            "@context": "https://schema.org",
            "@type": "ParcelDelivery",
            "trackingNumber": t.group(1),
            "provider": {
                "@type": "Organization",
                "@id": "parcelforce",
                "name": "Parcelforce",
            },
        }
        Path(f"parcelforce-{t.group(1)}.parcel.json").write_text(
            json.dumps(parcel, ensure_ascii=False), encoding="utf-8"
        )
        return 0

    tracking = m.group("tracking")
    merchant = m.group("merchant").strip()
    sh, sm = (int(x) for x in m.group("start").split(":"))
    eh, em = (int(x) for x in m.group("end").split(":"))

    if mail.date is None:
        return 0
    # "Today" is the day the mail was sent, as the recipient saw it.
    day = mail.date
    if day.tzinfo is not None:
        day = day.astimezone(ZoneInfo("Europe/London"))
    day = day.replace(tzinfo=None)
    window_start = localize(
        day.replace(hour=sh, minute=sm, second=0, microsecond=0), "Europe/London"
    )
    window_end = localize(
        day.replace(hour=eh, minute=em, second=0, microsecond=0), "Europe/London"
    )

    parcel = {
        "@context": "https://schema.org",
        "@type": "ParcelDelivery",
        "trackingNumber": tracking,
        "deliveryStatus": "OutForDelivery",
        "provider": {
            "@type": "Organization",
            "@id": "parcelforce",
            "name": "Parcelforce",
        },
        "merchant": {"@type": "Organization", "name": merchant},
        "expectedArrivalFrom": window_start.isoformat(),
        "expectedArrivalUntil": window_end.isoformat(),
    }

    Path(f"parcelforce-{tracking}.parcel.json").write_text(
        json.dumps(parcel, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
