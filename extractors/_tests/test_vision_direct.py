"""Tests for the Vision Direct order-confirmation extractor."""

from __future__ import annotations


def test_order_confirmation_emits_receipt(run_extractor):
    out = run_extractor("vision-direct", "vision-direct-order-confirmation.eml")
    assert set(out) == {"vision-direct-99999999.receipt.json"}
    assert out["vision-direct-99999999.receipt.json"] == {
        "@context": "https://schema.org",
        "@type": "Order",
        "merchant": "Vision Direct",
        "orderNumber": "99999999",
        "orderDate": "2026-12-07",
        "orderedItem": {
            "@type": "Product",
            "name": "ACUVUE Example 1-Day 90",
        },
        "priceSpecification": {
            "@type": "PriceSpecification",
            "price": 130.98,
            "priceCurrency": "GBP",
        },
    }
