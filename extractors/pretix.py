#!/usr/bin/env python3
"""Pretix ticket-download mails (self-hosted ticketing).

Pretix (https://pretix.eu) is self-hosted by each event organizer, so
there is no shared sending domain or DKIM identity. The mails have
two consistent markers instead:

- `X-Mailer: pretix` header on every outbound message.
- A bracketed event short code in the subject followed by the literal
  `Ticket-Download` template name (e.g. `[EX25] Ticket-Download`).

The HTML body lays out an order summary table with the order code,
the event date (single day or a range), the location, and a line per
ordered ticket. The event's display name is the text of the `<h2>`
that wraps the organizer link (`tickets.<host>/<slug>/`); falls back
to the `From:` display name.

We emit an `EventReservation` keyed on the order code and pass any
attached PDF or Apple Wallet pkpass through as `.ticket.<ext>` blobs.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message, strip_html

SUBJECT_RE = re.compile(r"^\[(?P<code>[^\]]+)\]\s+Ticket-Download\s*$", re.IGNORECASE)
ORDER_CODE_RE = re.compile(r"Order code:\s*([A-Z0-9]{4,})", re.IGNORECASE)
PRETIX_ORDER_URL_RE = re.compile(
    r'href="https?://[^"/]+/[^"/]+/order/(?P<code>[A-Z0-9]+)/'
)
EVENT_HEADING_RE = re.compile(
    r"<h2[^>]*>\s*<a[^>]*>(?P<name>.+?)</a>\s*</h2>",
    re.DOTALL | re.IGNORECASE,
)

# "Dec. 27 - 30, 2026", "Dec. 27 - Jan. 2, 2027" (en-dash in practice),
# or a single day "Dec. 27, 2026".
DATE_RANGE_RE = re.compile(
    r"(?P<start_mon>[A-Z][a-z]+)\.?\s+(?P<start_day>\d{1,2})"
    r"(?:\s*[-–—]\s*(?:(?P<end_mon>[A-Z][a-z]+)\.?\s+)?(?P<end_day>\d{1,2}))?"
    r",?\s+(?P<year>\d{4})"
)

MONTHS = {
    "Jan": 1,
    "January": 1,
    "Feb": 2,
    "February": 2,
    "Mar": 3,
    "March": 3,
    "Apr": 4,
    "April": 4,
    "May": 5,
    "Jun": 6,
    "June": 6,
    "Jul": 7,
    "July": 7,
    "Aug": 8,
    "August": 8,
    "Sep": 9,
    "Sept": 9,
    "September": 9,
    "Oct": 10,
    "October": 10,
    "Nov": 11,
    "November": 11,
    "Dec": 12,
    "December": 12,
}


def is_pretix(mail) -> bool:
    """`X-Mailer: pretix` is the one reliable organizer-independent marker."""
    header = mail.headers.get("X-Mailer") or mail.headers.get("x-mailer")
    return isinstance(header, str) and "pretix" in header.lower()


def parse_event_code(subject: str | None) -> str | None:
    if not subject:
        return None
    m = SUBJECT_RE.match(subject.strip())
    return m.group("code").strip() if m else None


def parse_date_range(text: str) -> tuple[datetime, datetime] | None:
    m = DATE_RANGE_RE.search(text)
    if m is None:
        return None
    start_month = MONTHS.get(m.group("start_mon"))
    end_month_name = m.group("end_mon") or m.group("start_mon")
    end_month = MONTHS.get(end_month_name)
    if start_month is None or end_month is None:
        return None
    try:
        year = int(m.group("year"))
        start_day = int(m.group("start_day"))
        end_day = int(m.group("end_day") or m.group("start_day"))
        start = datetime(year, start_month, start_day)
        end = datetime(year, end_month, end_day)
    except ValueError:
        return None
    return start, end


def find_location(lines: list[str]) -> str | None:
    """Pick the value cell immediately after a `Location:` label."""
    for index, line in enumerate(lines):
        if re.match(r"^\s*Location:\s*$", line, re.IGNORECASE):
            for candidate in lines[index + 1 :]:
                stripped = candidate.strip()
                if stripped:
                    return stripped
    return None


def find_event_name(html: str, fallback: str | None) -> str | None:
    m = EVENT_HEADING_RE.search(html)
    if m is not None:
        name = strip_html(m.group("name")).strip()
        if name:
            return name
    return fallback


def slugify(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.+-]+", "-", value).strip("-")
    return cleaned or fallback


def ticket_extension(filename: str, mime_type: str) -> str | None:
    name = filename.lower()
    if name.endswith(".pdf") or mime_type == "application/pdf":
        return "pdf"
    if name.endswith(".pkpass") or mime_type == "application/vnd.apple.pkpass":
        return "pkpass"
    return None


def main() -> int:
    mail = read_message()
    if not mail.html or not is_pretix(mail):
        return 0

    event_code = parse_event_code(mail.subject)
    if event_code is None:
        return 0

    text = strip_html(mail.html, block_tags=True)
    lines = text.split("\n")

    order_code = None
    if (m := ORDER_CODE_RE.search(text)) is not None:
        order_code = m.group(1)
    elif (m := PRETIX_ORDER_URL_RE.search(mail.html)) is not None:
        order_code = m.group("code")
    if not order_code:
        return 0

    dates = parse_date_range(text)
    if dates is None:
        return 0
    start, end = dates

    location = find_location(lines)
    event_name = find_event_name(mail.html, mail.from_name) or event_code

    reservation: dict = {
        "@context": "https://schema.org",
        "@type": "EventReservation",
        "reservationNumber": f"pretix-{event_code.lower()}-{order_code}",
        "reservationFor": {
            "@type": "Event",
            "name": event_name,
            "startDate": start.strftime("%Y-%m-%d"),
            "endDate": end.strftime("%Y-%m-%d"),
        },
        "provider": {"@type": "Organization", "name": "pretix"},
    }
    if location:
        reservation["reservationFor"]["location"] = {
            "@type": "Place",
            "name": location,
        }

    slug = slugify(f"{event_code.lower()}-{order_code}", fallback="pretix")
    Path(f"pretix-{slug}.reservation.json").write_text(
        json.dumps(reservation, ensure_ascii=False), encoding="utf-8"
    )

    for attachment in mail.attachments:
        ext = ticket_extension(attachment.filename or "", attachment.mime_type)
        if ext is None:
            continue
        Path(f"pretix-{slug}.ticket.{ext}").write_bytes(attachment.bytes)

    return 0


if __name__ == "__main__":
    sys.exit(main())
