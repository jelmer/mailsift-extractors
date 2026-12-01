#!/usr/bin/env python3
"""Hyperoptic broadband bill-ready notification.

`no_reply@hyperoptic.com` sends a `Your Hyperoptic bill is ready` mail
when a monthly bill is issued. It is HTML-only and carries no PDF; the
useful fields in the rendered body are the amount due and the number of
calendar days to pay:

    Please note that £36.00 will be due for payment in 14 calendar days.

No explicit invoice number, so we synthesise one from the mail date so
re-sends collapse onto the same `.bill.json`.

The sibling `hyperoptic` extractor handles the later `Thanks for your
payment` mail that carries the PDF receipt.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message, strip_html

# `£36.00 will be due for payment in 14 calendar days.`
AMOUNT_DUE_RE = re.compile(
    r"£\s*(?P<amount>[0-9]+(?:\.[0-9]{2})?)\s+will be due for payment"
    r"\s+in\s+(?P<days>\d+)\s+calendar\s+days",
    re.IGNORECASE,
)


def main() -> int:
    mail = read_message()
    if not mail.html or not mail.date:
        return 0

    text = strip_html(mail.html, block_tags=True)
    m = AMOUNT_DUE_RE.search(text)
    if not m:
        return 0

    amount = float(m.group("amount"))
    due_date = (mail.date + timedelta(days=int(m.group("days")))).date()
    invoice_id = mail.date.strftime("%Y-%m-%d")

    bill: dict = {
        "@context": "https://schema.org",
        "@type": "Invoice",
        "payee": "Hyperoptic",
        "invoiceNumber": invoice_id,
        "totalPaymentDue": {
            "@type": "PriceSpecification",
            "price": amount,
            "priceCurrency": "GBP",
        },
        "paymentDueDate": due_date.strftime("%Y-%m-%d"),
    }

    slug = f"hyperoptic-{invoice_id}"
    Path(f"{slug}.bill.json").write_text(
        json.dumps(bill, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
