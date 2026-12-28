"""Tests for the generic schema.org ld+json extractor.

The schema-ld extractor doesn't massage the JSON - it dumps each
recognised reservation object as a `.reservation.json` straight from
the HTML body's ld+json blocks. The Rust converter handles iCalendar
rendering from there.
"""

from __future__ import annotations


def test_flight_reservation_passthrough(run_extractor):
    out = run_extractor("schema-ld", "schema-flight.eml")
    assert set(out) == {"FR1234-ABC123.reservation.json"}
    assert out["FR1234-ABC123.reservation.json"] == {
        "@context": "https://schema.org",
        "@type": "FlightReservation",
        "reservationNumber": "FR1234-ABC123",
        "underName": {"@type": "Person", "name": "Test"},
        "reservationFor": {
            "@type": "Flight",
            "flightNumber": "1234",
            "airline": {"@type": "Airline", "name": "Ryanair", "iataCode": "FR"},
            "departureAirport": {
                "@type": "Airport",
                "iataCode": "DUB",
                "name": "Dublin",
            },
            "arrivalAirport": {
                "@type": "Airport",
                "iataCode": "BCN",
                "name": "Barcelona",
            },
            "departureTime": "2026-07-20T18:00:00+00:00",
            "arrivalTime": "2026-07-20T22:00:00+02:00",
        },
    }


def test_line_wrapped_json_is_recovered(run_extractor):
    # The sender's mail system wrapped the long ld+json line to fit
    # SMTP's line limit, putting a raw line break inside the airline
    # name. Strict JSON rejects that; the block must still be read, with
    # the inserted break dropped.
    out = run_extractor("schema-ld", "schema-flight-wrapped.eml")
    assert set(out) == {"ABC123.reservation.json"}
    flight = out["ABC123.reservation.json"]["reservationFor"]
    assert flight["provider"]["name"] == "Example Airlines"
    assert flight["flightNumber"] == "100"


def test_trainline_train_reservation_passthrough(run_extractor):
    # The Trainline booking confirmation already carries a
    # `TrainReservation` ld+json block. No vendor extractor needed -
    # the generic schema-ld pass picks it up unchanged.
    out = run_extractor("schema-ld", "trainline-confirmation.eml")
    assert set(out) == {"700000000000.reservation.json"}
    res = out["700000000000.reservation.json"]
    assert res["@type"] == "TrainReservation"
    assert res["reservationNumber"] == "700000000000"
    assert res["reservationFor"]["departureStation"]["name"] == (
        "London St Pancras International"
    )
    assert res["reservationFor"]["arrivalStation"]["name"] == ("Ashford International")
    assert res["reservationFor"]["departureTime"] == "2026-03-15T10:40:00+00:00"
    assert res["reservationFor"]["arrivalTime"] == "2026-03-15T11:19:00+00:00"


def test_noncanonical_datetimes_are_canonicalised(run_extractor):
    # Vendors emit DateTime fields with a space separator or an offset
    # without a colon; schema-ld rewrites them to ISO-8601 so the Rust
    # converter accepts them.
    out = run_extractor("schema-ld", "schema-noncanonical-datetime.eml")
    assert set(out) == {"BISTRO-42.reservation.json"}
    res = out["BISTRO-42.reservation.json"]
    assert res["startTime"] == "2025-07-04T14:05:00"
    assert res["endTime"] == "2025-07-04T16:05:00+02:00"


def test_datetime_in_a_date_field_is_canonicalised(run_extractor):
    # Some vendors put a full timestamp into schema.org `Date`-typed
    # fields like `startDate`/`endDate`. The normaliser is value-driven,
    # not key-driven, so it rewrites the timestamp regardless of the
    # containing field's canonical type. Bare Dates (no time component)
    # still pass through untouched.
    out = run_extractor("schema-ld", "schema-datetime-in-date-field.eml")
    assert set(out) == {"LIDO-99.reservation.json"}
    for_ = out["LIDO-99.reservation.json"]["reservationFor"]
    assert for_["startDate"] == "2025-08-28T12:00:00"
    assert for_["endDate"] == "2025-08-28T12:50:00"


def test_naive_times_get_the_offset_of_their_place(run_extractor):
    out = run_extractor("schema-ld", "schema-naive-datetimes.eml")
    assert set(out) == {
        "NAIVE-FLIGHT.reservation.json",
        "NAIVE-HOTEL.reservation.json",
        "NAIVE-EVENT.reservation.json",
    }
    flight = out["NAIVE-FLIGHT.reservation.json"]
    assert flight["reservationFor"]["departureTime"] == "2025-12-01T13:30:00+01:00"
    assert flight["reservationFor"]["arrivalTime"] == "2025-12-01T15:45:00-05:00"
    # Nothing says where the booking was made.
    assert flight["bookingTime"] == "2025-11-03T09:00:00"
    hotel = out["NAIVE-HOTEL.reservation.json"]
    assert hotel["checkinTime"] == "2025-12-01T15:00:00-07:00"
    assert hotel["checkoutTime"] == "2025-12-03"
    # The venue's country has several zones and its town isn't known.
    event = out["NAIVE-EVENT.reservation.json"]
    assert event["reservationFor"]["startDate"] == "2025-12-02T20:00:00"


def test_numeric_reservation_number_becomes_a_string(run_extractor):
    out = run_extractor("schema-ld", "schema-numeric-reservation-number.eml")
    assert set(out) == {"1000000001.reservation.json"}
    res = out["1000000001.reservation.json"]
    assert res["reservationNumber"] == "1000000001"
    assert res["reservedTicket"]["ticketNumber"] == "1000000001"


def test_instant_localizable_is_converted(run_extractor):
    out = run_extractor("schema-ld", "schema-instant-localizable.eml")
    assert out["TABLE-77.reservation.json"]["startTime"] == (
        "2025-08-28T19:00:00+02:00"
    )


def test_subscription_offer_emitted(run_extractor):
    # An `Order` confirmation carrying an `Offer` with a
    # `subscriptionDuration` triggers a `.subscription.json` artifact
    # alongside any reservations.
    out = run_extractor("schema-ld", "schema-subscription.eml")
    assert set(out) == {"StreamingCo-Standard.subscription.json"}
    sub = out["StreamingCo-Standard.subscription.json"]
    assert sub["subscriptionDuration"] == "P1M"
    assert sub["name"] == "StreamingCo Standard"
    assert sub["price"] == "9.99"


def test_renfe_multi_leg_train_reservation_passthrough(run_extractor):
    # Renfe's "Confirmacion de venta" mail carries one
    # `TrainReservation` ld+json per leg, sharing a single
    # `reservationNumber`. schema-ld de-duplicates by appending a
    # suffix when the slug collides.
    out = run_extractor("schema-ld", "renfe-confirmation.eml")
    assert set(out) == {
        "FFFFFF.reservation.json",
        "FFFFFF-1.reservation.json",
    }
    first_leg = out["FFFFFF.reservation.json"]
    second_leg = out["FFFFFF-1.reservation.json"]
    assert first_leg["reservationFor"]["trainNumber"] == "00621"
    assert first_leg["reservationFor"]["departureStation"]["name"] == "VIGO URZAIZ"
    assert second_leg["reservationFor"]["trainNumber"] == "00282"
    assert (
        second_leg["reservationFor"]["arrivalStation"]["name"]
        == "SAN SEBASTIAN-DONOSTIA"
    )


def test_attachment_named_after_the_booking_is_its_ticket(run_extractor):
    out = run_extractor("schema-ld", "schema-bus-boarding-pass.eml")
    # The terms carry no booking reference and the PNG isn't a PDF, so
    # only the boarding pass is filed.
    assert set(out) == {
        "1000000002.reservation.json",
        "1000000002-ticket.ticket.pdf",
    }
    assert out["1000000002-ticket.ticket.pdf"] == b"%PDF-1.4 boarding pass"


def test_no_ticket_without_an_attachment(run_extractor):
    out = run_extractor("schema-ld", "schema-numeric-reservation-number.eml")
    assert not any(name.endswith((".ticket.pdf", ".ticket.pkpass")) for name in out)
