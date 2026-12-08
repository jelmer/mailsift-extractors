#!/usr/bin/env python3
"""Vision Direct contact-lens order confirmations.

Sent from `news@e-visiondirect.com` with a localized "We've got your
order, <name>" subject. HTML-only; no schema.org markup. The body
has a stable layout with labels on one line and values on the next:

    Order details

    Your order number:

    36209912

    Estimated delivery date:

    08/12/2026

    ...

    Your item

    ACUVUE OASYS 1-Day with HydraLuxeTM Technology 90

    ...

    Order total:

    £ 130.98

We emit a `.receipt.json` keyed on the order number.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message, strip_html

ORDER_NUMBER_LABEL_RE = re.compile(r"^Your order number:?\s*$", re.IGNORECASE)
ORDER_NUMBER_VALUE_RE = re.compile(r"^(\d{6,})$")
ORDER_TOTAL_LABEL_RE = re.compile(r"^Order total:?\s*$", re.IGNORECASE)
AMOUNT_RE = re.compile(r"^(?P<symbol>[£€$])\s*(?P<amount>[0-9,]+(?:\.[0-9]{2})?)\s*$")
ITEM_HEADER_RE = re.compile(r"^Your item\s*$", re.IGNORECASE)

CURRENCY_FROM_SYMBOL = {"£": "GBP", "€": "EUR", "$": "USD"}


def next_value(lines: list[str], index: int) -> tuple[int, str] | None:
    """Return (line-index, stripped text) of the next non-empty line after `index`."""
    for i in range(index + 1, len(lines)):
        candidate = lines[i].strip()
        if candidate:
            return i, candidate
    return None


def find_order_number(lines: list[str]) -> str | None:
    for index, line in enumerate(lines):
        if ORDER_NUMBER_LABEL_RE.match(line.strip()):
            after = next_value(lines, index)
            if after is None:
                continue
            if ORDER_NUMBER_VALUE_RE.match(after[1]):
                return after[1]
    return None


def find_order_total(lines: list[str]) -> tuple[float, str] | None:
    for index, line in enumerate(lines):
        if ORDER_TOTAL_LABEL_RE.match(line.strip()):
            after = next_value(lines, index)
            if after is None:
                continue
            m = AMOUNT_RE.match(after[1])
            if m is None:
                continue
            currency = CURRENCY_FROM_SYMBOL.get(m.group("symbol"))
            if currency is None:
                continue
            amount = float(m.group("amount").replace(",", ""))
            return amount, currency
    return None


def find_item_name(lines: list[str]) -> str | None:
    for index, line in enumerate(lines):
        if ITEM_HEADER_RE.match(line.strip()):
            after = next_value(lines, index)
            if after is not None:
                return after[1]
    return None


def main() -> int:
    mail = read_message()
    if not mail.html:
        return 0

    text = strip_html(mail.html, block_tags=True)
    lines = text.split("\n")

    order_number = find_order_number(lines)
    if order_number is None:
        return 0

    total = find_order_total(lines)
    if total is None:
        return 0
    amount, currency = total

    receipt: dict = {
        "@context": "https://schema.org",
        "@type": "Order",
        "merchant": "Vision Direct",
        "orderNumber": order_number,
        "priceSpecification": {
            "@type": "PriceSpecification",
            "price": amount,
            "priceCurrency": currency,
        },
    }
    if mail.date:
        receipt["orderDate"] = mail.date.strftime("%Y-%m-%d")

    item_name = find_item_name(lines)
    if item_name:
        receipt["orderedItem"] = {"@type": "Product", "name": item_name}

    Path(f"vision-direct-{order_number}.receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
