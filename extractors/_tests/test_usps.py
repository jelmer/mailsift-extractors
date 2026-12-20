"""Tests for the USPS Tracking notification extractor."""

from __future__ import annotations


def test_delivered_to_parcel_locker(run_extractor):
    out = run_extractor("usps", "usps-delivered.eml")
    assert set(out) == {"usps-9400100000000000000002.parcel.json"}
    parcel = out["usps-9400100000000000000002.parcel.json"]
    assert parcel["@type"] == "ParcelDelivery"
    assert parcel["trackingNumber"] == "9400100000000000000002"
    assert parcel["provider"] == {
        "@type": "Organization",
        "@id": "usps",
        "name": "USPS",
    }
    assert parcel["deliveryStatus"] == "Delivered"
    assert parcel["actualDeliveryTime"] == "2026-11-01T13:02:00-10:00"
    assert parcel["merchant"] == "EXAMPLE SHOP"
    assert parcel["trackingUrl"].endswith("tLabels=9400100000000000000002")
    # The delivery address stays out of the record.
    assert "HONOLULU" not in str(parcel)


def test_expected_delivery_window(run_extractor):
    out = run_extractor("usps", "usps-expected-delivery.eml")
    parcel = out["usps-9400100000000000000003.parcel.json"]
    assert parcel["expectedArrivalFrom"] == "2026-12-08T11:15:00-10:00"
    assert parcel["expectedArrivalUntil"] == "2026-12-08T14:15:00-10:00"
    assert parcel["merchant"] == "EXAMPLE SHOP"
    assert "HONOLULU" not in str(parcel)


def test_status_from_subject():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[1] / "usps.py"
    spec = importlib.util.spec_from_file_location("usps", path)
    usps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(usps)
    assert (
        usps.status_from_subject("USPS® Item Out for Delivery 9400") == "OutForDelivery"
    )
    assert (
        usps.status_from_subject("USPS® Item Delivered, Front Door/Porch 9400")
        == "Delivered"
    )
    assert usps.status_from_subject("USPS® Something new 9400") is None


def test_parse_expected_day_only():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[1] / "usps.py"
    spec = importlib.util.spec_from_file_location("usps", path)
    usps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(usps)
    assert usps.parse_expected(
        "USPS® Expected Delivery by Friday, December 11, 2026 arriving by 9:00pm 9400",
        frozenset(),
    ) == ("2026-12-11", "2026-12-11")
    assert (
        usps.parse_expected("USPS® Item Delivered, Front Door/Porch 9400", frozenset())
        is None
    )


def test_split_state_stays_floating():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[1] / "usps.py"
    spec = importlib.util.spec_from_file_location("usps", path)
    usps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(usps)
    text = "Your item was delivered at 1:02 pm on November 3, 2026 in ALPHAVILLE, FL 32501."
    assert usps.delivery_zones(text) == frozenset()
    # A town that is known settles which part of the state it is.
    assert usps.delivery_zones(
        "Your item was delivered at 1:02 pm on November 3, 2026 in PENSACOLA, FL 32501."
    ) == {"America/Chicago"}
    assert usps.parse_delivered_at(text, frozenset()) == "2026-11-03T13:02:00"
    # A sorting facility is not where the parcel is going.
    assert (
        usps.delivery_zones("Your item arrived at a facility in LOS ANGELES, CA 90001.")
        == frozenset()
    )
    assert usps.delivery_zones(
        "Your item was delivered at 9:00 am on July 1, 2026 in DENVER, CO 80202."
    ) == {"America/Denver"}
