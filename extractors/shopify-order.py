#!/usr/bin/env python3
"""Generic Shopify-templated order confirmations.

Many Shopify-hosted shops use the stock notification templates almost
unchanged. They produce two mail types we care about:

- Order confirmation: subject like `Order #100002 confirmed`. Plain
  text body carries `Order #<id>`, an order summary table with item
  lines and a `Total\\n\\n£42.30 GBP`-style line. Emit a
  `.receipt.json`.
- Shipment notification: subject like `A shipment from order #<id> is
  on the way`. Body carries the same order id plus a line
  `<Carrier> tracking number: <number>`. Emit a `.parcel.json`.

The merchant name is derived from the sender's own domain when the
shop mails from that domain, or from the `From:` display name when
mail is routed through one of Shopify's shared relays (`t.` /
`g.shopifyemail.com`). Dispatch is driven by DKIM: the manifest
whitelists the signing domains Shopify uses so every shop works
without a per-shop `from_domains` list.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))

from mailsift_extractor import read_message

# Shopify's transactional/marketing relays that stand in for a shop's
# own domain. Mail from these carries the shop's identity in the
# display name, not the sender address, so `merchant_from_address` has
# to fall back to the display name for these.
_SHOPIFY_RELAY_DOMAINS = ("shopifyemail.com",)

# `Order #100002`, `order BP427930`; on one line, with a digit, so
# `Order summary` or `Order` above the date doesn't match.
ORDER_ID_RE = re.compile(r"\border[ \t]+#?([A-Za-z]*\d[A-Za-z0-9]*)", re.IGNORECASE)
# Item line in the order-summary table: "Product name × 1" then a
# blank line then "£12.34". Names can contain almost anything except a
# newline; the × is unicode U+00D7 in the wire template.
# A product with options has a variant line (size, colour) between the
# name and the price: "Widget × 1\n\nLarge\n\n$20.00". A long name
# is wrapped onto further lines.
_WRAPPED_NAME = r"(?P<name>[^\n]+?(?:\r?\n[^\r\n]+?)*?)"
ITEM_RE = re.compile(
    rf"^{_WRAPPED_NAME}\s*[×x]\s*(?P<qty>\d+)\s*\n\s*\n"
    r"(?:(?![£€$])[^\n]+\n\s*\n){0,3}"
    r"(?P<symbol>[£€$])(?P<price>[0-9]+(?:\.[0-9]{2})?)",
    re.MULTILINE,
)
# Final "Total" line: `Total\n\n£42.30 GBP` - the currency suffix is
# what disambiguates the line from the subtotal.
TOTAL_RE = re.compile(
    r"^Total\s*\n\s*\n(?P<symbol>[£€$])(?P<price>[0-9]+(?:\.[0-9]{2})?)\s+(?P<currency>[A-Z]{3})",
    re.MULTILINE,
)
# Carrier tracking line. The label varies (`DPD tracking number`,
# `Special Care tracking number`, `Royal Mail tracking number`, ...);
# the value is alphanumeric. Restrict the carrier label to non-newline
# whitespace so we don't slurp surrounding lines.
TRACKING_RE = re.compile(
    r"^(?P<carrier>[A-Za-z][A-Za-z0-9 ]*?)\s+tracking\s+number:\s*(?P<number>[A-Za-z0-9]+)",
    re.MULTILINE | re.IGNORECASE,
)
# Multi-parcel shipment: `DPD tracking numbers:` (plural) on one line,
# then each number on its own line, optionally followed by a URL line
# wrapped in parens. Patch (patchplants.com) uses this layout when a
# shipment spans multiple parcels.
TRACKING_LIST_RE = re.compile(
    r"^(?P<carrier>[A-Za-z][A-Za-z0-9 ]*?)\s+tracking\s+numbers:\s*$",
    re.MULTILINE | re.IGNORECASE,
)
# A tracking number by itself on a line. Alphanumeric, at least 6
# characters so we don't grab stray short tokens.
TRACKING_NUMBER_LINE_RE = re.compile(r"^(?P<number>[A-Za-z0-9]{6,})\s*$")

SYMBOL_TO_CURRENCY = {"£": "GBP", "€": "EUR", "$": "USD"}

# Characters that aren't safe as a filename component. Anything else
# collapses to a single `-` for the artifact filename slug.
_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9]+")


def merchant_slug(merchant: str) -> str:
    """Kebab-cased lowercased merchant name, for use in a filename."""
    return _UNSAFE_FILENAME_RE.sub("-", merchant).strip("-").lower() or "shop"


# Map the parsed carrier label (as it appears in the body) to our
# canonical carrier ids. Anything we don't recognise gets the slugged
# carrier name verbatim so the parcels target still has *something*.
# Keys are lowercased with the spaces taken out, since shops write
# both `Royal Mail` and `RoyalMail`.
CARRIER_MAP = {
    "dpd": "dpd",
    "royalmail": "royal-mail",
    "specialcare": "royal-mail",  # The Pi Hut's "Special Care" is Royal Mail Tracked
    "dhl": "dhl",
    "dhlexpress": "dhl",
    "fedex": "fedex",
    "ups": "ups",
    "evri": "evri",
    "yodel": "yodel",
    "parcelforce": "parcelforce",
}
CARRIER_NAMES = {
    "dpd": "DPD",
    "royal-mail": "Royal Mail",
    "dhl": "DHL",
    "fedex": "FedEx",
    "ups": "UPS",
    "evri": "Evri",
    "yodel": "Yodel",
    "parcelforce": "Parcelforce",
}
# `Raspberry Pi Pico W × 1` under "Items in this shipment", each
# perhaps followed by a variant line.
SHIPMENT_ITEMS_RE = re.compile(
    r"^Items in this shipment\s*\n-+\s*\n(?P<items>.*?)(?:^If you have any questions|\Z)",
    re.MULTILINE | re.DOTALL,
)
SHIPMENT_ITEM_RE = re.compile(rf"^{_WRAPPED_NAME}\s+×\s*\d+\s*$", re.MULTILINE)

# Signing domains that are Shopify's own infrastructure.
_SHOPIFY_DKIM_SUFFIXES = (".myshopify.com", ".shopifyemail.com")
# `header.d=` per RFC 8601; Gmail writes only `header.i=@domain`.
_DKIM_PASS_RE = re.compile(
    r"\bdkim=pass\b[^;]*?\bheader\.(?:d=\"?|i=\"?[^@\s;\"]*@)([A-Za-z0-9.-]+)",
    re.IGNORECASE,
)


def signed_by_shopify(mail) -> bool:
    """Did a Shopify-owned domain pass DKIM, per the topmost
    Authentication-Results header (the one mailsift trusts too)?"""
    results = mail.message.get("Authentication-Results") or ""
    # The leading dot also lets the bare `shopifyemail.com` match.
    return any(
        ("." + d.lower()).endswith(_SHOPIFY_DKIM_SUFFIXES)
        for d in _DKIM_PASS_RE.findall(results)
    )


def sent_through_shopify(mail) -> bool:
    """Shopify's mailer stamps its own Message-ID domain and Feedback-ID,
    also for shops that sign with their own domain."""
    message_id = (mail.message.get("Message-ID") or "").strip().lower()
    feedback_id = (mail.message.get("Feedback-ID") or "").strip().lower()
    return message_id.endswith("@shopify.com>") or feedback_id.endswith(":shopify")


def merchant_name(mail) -> str:
    """Pick the shop name for the artifact filename and record.

    When the sender domain is one of Shopify's own relays
    (`t.shopifyemail.com`, `g.shopifyemail.com`, ...) the address is a
    shared shopify-hosted mailer that carries no shop identity in the
    domain, so we lift the shop name from the `From:` display name.
    Shops that send from their own domain keep the domain-based
    heuristic; changing that would rename every existing artifact.
    """
    from_address = mail.from_address or ""
    domain = from_address.rsplit("@", 1)[-1].lower() if "@" in from_address else ""

    is_relay = any(
        domain == d or domain.endswith("." + d) for d in _SHOPIFY_RELAY_DOMAINS
    )
    if is_relay:
        return _display_name(mail) or "Shop"

    if domain:
        # `contact@thepihut.com` -> "thepihut.com" -> "Thepihut".
        return domain.split(".")[0].capitalize()
    return "Shop"


def _display_name(mail) -> str:
    """Return the RFC 5322 display name from `From:`, empty if none.

    Falls through the raw header because [`mail.from_address`] has
    already had the address half extracted; we want the phrase.
    """
    raw = mail.message.get("From") if hasattr(mail, "message") else None
    if not raw:
        return ""
    import email.utils

    name, _ = email.utils.parseaddr(raw)
    return name.strip()


def order_id(text: str, mail) -> str | None:
    """From the subject, or failing that the body, which some shops
    leave out."""
    m = ORDER_ID_RE.search(mail.subject or "") or ORDER_ID_RE.search(text)
    return m.group(1) if m else None


def emit_receipt(text: str, mail) -> bool:
    order = order_id(text, mail)
    total_m = TOTAL_RE.search(text)
    if not (order and total_m):
        return False
    merchant = merchant_name(mail)
    items = []
    for item_m in ITEM_RE.finditer(text):
        items.append(
            {
                "@type": "OrderItem",
                "orderedItem": {
                    "@type": "Product",
                    "name": " ".join(item_m.group("name").split()),
                },
                "orderQuantity": int(item_m.group("qty")),
                "orderItemSubtotal": {
                    "@type": "PriceSpecification",
                    "price": float(item_m.group("price")),
                    "priceCurrency": SYMBOL_TO_CURRENCY.get(
                        item_m.group("symbol"), "USD"
                    ),
                },
            }
        )
    receipt: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "Order",
        "merchant": merchant,
        "orderNumber": order,
        "priceSpecification": {
            "@type": "PriceSpecification",
            "price": float(total_m.group("price")),
            "priceCurrency": total_m.group("currency"),
        },
    }
    if mail.date:
        receipt["orderDate"] = mail.date.strftime("%Y-%m-%d")
    if items:
        receipt["orderedItem"] = items
    Path(f"{merchant_slug(merchant)}-{order}.receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False), encoding="utf-8"
    )
    return True


def shipment_item_names(text: str) -> list[str]:
    section_m = SHIPMENT_ITEMS_RE.search(text)
    if not section_m:
        return []
    return [
        " ".join(m.group("name").split())
        for m in SHIPMENT_ITEM_RE.finditer(section_m.group("items"))
    ]


def tracking_numbers(text: str) -> list[tuple[str, str]]:
    """Return every `(carrier_label, tracking_number)` found in the body.

    Covers two Shopify layouts:
    - singular `<Carrier> tracking number: <N>` on one line.
    - plural `<Carrier> tracking numbers:` then one number per
      subsequent line, as Patch uses for multi-parcel shipments. The
      list ends at the first non-blank line that isn't a bare tracking
      number or a URL wrapped in parens.
    """
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in TRACKING_RE.finditer(text):
        number = m.group("number")
        if number not in seen:
            seen.add(number)
            found.append((m.group("carrier").strip(), number))
    for m in TRACKING_LIST_RE.finditer(text):
        carrier = m.group("carrier").strip()
        for line in text[m.end() :].splitlines()[1:]:
            stripped = line.strip()
            if not stripped or stripped.startswith("("):
                continue
            num_m = TRACKING_NUMBER_LINE_RE.match(stripped)
            if not num_m:
                break
            number = num_m.group("number")
            if number not in seen:
                seen.add(number)
                found.append((carrier, number))
    return found


def emit_parcel(text: str, mail, status: str) -> bool:
    numbers = tracking_numbers(text)
    if not numbers:
        return False
    order = order_id(text, mail)
    merchant = merchant_name(mail)
    products = [
        {"@type": "Product", "name": name} for name in shipment_item_names(text)
    ]
    for carrier_label, tracking_number in numbers:
        carrier_id = CARRIER_MAP.get(
            re.sub(r"\s+", "", carrier_label.lower()),
            carrier_label.lower().replace(" ", "-"),
        )
        parcel: dict[str, object] = {
            "@context": "https://schema.org",
            "@type": "ParcelDelivery",
            "trackingNumber": tracking_number,
            "deliveryStatus": status,
            "provider": {
                "@type": "Organization",
                "@id": carrier_id,
                "name": CARRIER_NAMES.get(carrier_id, carrier_label),
            },
        }
        if order:
            parcel["orderNumber"] = order
        parcel["merchant"] = merchant
        if products:
            parcel["itemShipped"] = products[0] if len(products) == 1 else products

        Path(f"{merchant_slug(merchant)}-{tracking_number}.parcel.json").write_text(
            json.dumps(parcel, ensure_ascii=False), encoding="utf-8"
        )
    return True


def main() -> int:
    mail = read_message()
    subject = (mail.subject or "").strip()
    text = mail.text or ""
    if not text:
        return 0
    # The manifest's `@from` admits any sender signing for its own
    # domain; only Shopify's mailer may get past that route.
    if not signed_by_shopify(mail) and not sent_through_shopify(mail):
        return 0

    subject_lower = subject.lower()
    emitted_any = False
    # Order confirmation: `Order #N confirmed` (also seen: `Thank you
    # for your order!`, `Order confirmation`).
    if "confirmed" in subject_lower or "thank you for your order" in subject_lower:
        emitted_any |= emit_receipt(text, mail)
    # Shipment: `A shipment from order #N is on the way`.
    if "on the way" in subject_lower or "shipped" in subject_lower:
        emitted_any |= emit_parcel(text, mail, "OrderInTransit")
    # Some shops collapse confirmation and shipping into a single
    # "Order X has been delivered" mail; treat as parcel update.
    if "has been delivered" in subject_lower:
        emitted_any |= emit_parcel(text, mail, "OrderDelivered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
