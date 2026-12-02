"""Tests for the Hyperoptic bill-ready extractor."""

from __future__ import annotations


def test_bill_ready_emits_bill(run_extractor):
    out = run_extractor("hyperoptic-bill-ready", "hyperoptic-bill-ready.eml")
    assert set(out) == {"hyperoptic-2026-11-09.bill.json"}
    bill = out["hyperoptic-2026-11-09.bill.json"]
    assert bill["payee"] == "Hyperoptic"
    assert bill["invoiceNumber"] == "2026-11-09"
    assert bill["totalPaymentDue"] == {
        "@type": "PriceSpecification",
        "price": 36.0,
        "priceCurrency": "GBP",
    }
    # 9 Nov 2026 + 14 days = 23 Nov 2026
    assert bill["paymentDueDate"] == "2026-11-23"
