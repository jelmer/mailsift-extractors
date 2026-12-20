"""Tests for the Deutsche Bahn booking-confirmation extractor."""

from __future__ import annotations

DB = {"@type": "Organization", "name": "Deutsche Bahn"}
PASSENGER = {"@type": "Person", "name": "Test User"}


def station(name: str) -> dict:
    return {"@type": "TrainStation", "name": name}


def seat(section: str, number: str, kind: str = "Seat") -> dict:
    return {
        "@type": "Ticket",
        "ticketedSeat": {
            "@type": "Seat",
            "seatNumber": number,
            "seatingType": kind,
            "seatSection": section,
        },
    }


def leg(
    number: str, train: str, origin: str, destination: str, times, platforms, **extra
) -> dict:
    trip = {
        "@type": "TrainTrip",
        "provider": DB,
        "trainNumber": train,
        "departureStation": station(origin),
        "arrivalStation": station(destination),
        "departureTime": times[0],
        "arrivalTime": times[1],
    }
    if platforms[0] is not None:
        trip["departurePlatform"] = platforms[0]
    if platforms[1] is not None:
        trip["arrivalPlatform"] = platforms[1]
    return {
        "@context": "https://schema.org",
        "@type": "TrainReservation",
        "reservationNumber": number,
        "reservationStatus": "https://schema.org/ReservationConfirmed",
        "reservationFor": trip,
        **extra,
    }


def reservations(out: dict) -> dict:
    return {
        name: body for name, body in out.items() if name.endswith(".reservation.json")
    }


def tickets(out: dict) -> dict:
    return {name: body for name, body in out.items() if ".ticket." in name}


def test_night_train_with_couchette(run_extractor):
    """The 2012 mail is text-only; the passenger column sits beside the
    timetable rows and the couchette wraps onto two more lines."""
    out = run_extractor("deutsche-bahn", "deutsche-bahn-night-train.eml")
    assert reservations(out) == {
        "deutsche-bahn-aaaaaa-cnl-1234.reservation.json": leg(
            "AAAAAA",
            "CNL 1234",
            "Bremen Hbf",
            "Basel Bad Bf",
            ("2040-03-14T21:05:00+01:00", "2040-03-15T06:40:00+01:00"),
            ("7", "2"),
            underName=PASSENGER,
            reservedTicket=seat("101", "33", "Couchette"),
        ),
        "deutsche-bahn-aaaaaa-ice-271.reservation.json": leg(
            "AAAAAA",
            "ICE 271",
            "Basel Bad Bf",
            "Lübeck Hbf",
            ("2040-03-15T06:52:00+01:00", "2040-03-15T07:30:00+01:00"),
            ("3", "5"),
            underName=PASSENGER,
        ),
    }


def test_return_across_new_year(run_extractor):
    out = run_extractor("deutsche-bahn", "deutsche-bahn-return.eml")
    assert reservations(out) == {
        "deutsche-bahn-bbbbbb-ic-2001.reservation.json": leg(
            "BBBBBB",
            "IC 2001",
            "Kiel Hbf",
            "Erfurt Hbf",
            ("2044-12-31T22:10:00+01:00", "2045-01-01T04:55:00+01:00"),
            ("4", "1"),
            underName=PASSENGER,
            reservedTicket=seat("9", "11 12"),
        ),
        "deutsche-bahn-bbbbbb-ice-1502.reservation.json": leg(
            "BBBBBB",
            "ICE 1502",
            "Erfurt Hbf",
            "Kiel Hbf",
            ("2045-01-03T09:02:00+01:00", "2045-01-03T14:47:00+01:00"),
            ("2", "6"),
            underName=PASSENGER,
        ),
    }


def test_one_way_with_separate_reservation_column(run_extractor):
    out = run_extractor("deutsche-bahn", "deutsche-bahn-one-way.eml")
    assert reservations(out) == {
        "deutsche-bahn-900000000001-rb-12.reservation.json": leg(
            "900000000001",
            "RB 12",
            "Rostock Hbf",
            "Schwerin Hbf",
            ("2051-12-27T08:12:00+01:00", "2051-12-27T09:20:00+01:00"),
            ("2", "4"),
        ),
        "deutsche-bahn-900000000001-ice-803.reservation.json": leg(
            "900000000001",
            "ICE 803",
            "Schwerin Hbf",
            "Mainz Hbf",
            ("2051-12-27T09:41:00+01:00", "2051-12-27T15:02:00+01:00"),
            ("5", "3"),
            reservedTicket=seat("6", "21"),
        ),
    }


def test_deutschebahn_com_with_octet_stream_pdf(run_extractor):
    out = run_extractor("deutsche-bahn", "deutsche-bahn-deutschebahn-com.eml")
    assert reservations(out) == {
        "deutsche-bahn-cccccc-ic-3569.reservation.json": leg(
            "CCCCCC",
            "IC 3569",
            "Alphaville",
            "Betaburg",
            ("2046-07-20T19:24:00", "2046-07-20T20:51:00"),
            ("5", "2"),
            underName=PASSENGER,
        ),
        "deutsche-bahn-cccccc-re-20097.reservation.json": leg(
            "CCCCCC",
            "RE 20097",
            "Betaburg",
            "Gammastadt Hbf",
            ("2046-07-20T21:05:00", "2046-07-20T21:30:00"),
            ("3", "1"),
            underName=PASSENGER,
        ),
    }


def test_same_train_twice_is_dated(run_extractor):
    # Legs share the order number and are told apart by train number,
    # so a line taken out and back carries its date.
    out = run_extractor("deutsche-bahn", "deutsche-bahn-repeated-train.eml")
    assert reservations(out) == {
        "deutsche-bahn-dddddd-rb-12-2046-07-20.reservation.json": leg(
            "DDDDDD",
            "RB 12 (2046-07-20)",
            "Alphaville",
            "Betaburg",
            ("2046-07-20T08:00:00", "2046-07-20T08:40:00"),
            ("5", "2"),
            underName=PASSENGER,
        ),
        "deutsche-bahn-dddddd-rb-12-2046-07-21.reservation.json": leg(
            "DDDDDD",
            "RB 12 (2046-07-21)",
            "Alphaville",
            "Betaburg",
            ("2046-07-21T08:00:00", "2046-07-21T08:40:00"),
            ("5", "2"),
            underName=PASSENGER,
        ),
    }


def test_ticket_per_direction(run_extractor):
    # Since 2026 the subject reads "Buchungsbestätigung Deutsche Bahn
    # (Auftrag: <n>)" and each direction has a PDF of its own.
    out = run_extractor("deutsche-bahn", "deutsche-bahn-two-tickets.eml")
    assert reservations(out) == {
        "deutsche-bahn-900000000002-ice-143.reservation.json": leg(
            "900000000002",
            "ICE 143",
            "Alphaville",
            "Betaburg",
            ("2046-12-27T08:36:00", "2046-12-27T10:51:00"),
            ("1", None),
            reservedTicket=seat("23", "82"),
        ),
        "deutsche-bahn-900000000002-ice-617.reservation.json": leg(
            "900000000002",
            "ICE 617",
            "Betaburg",
            "Alphaville",
            ("2046-12-30T17:45:00", "2046-12-30T21:11:00"),
            (None, "2"),
            reservedTicket=seat("7", "103"),
        ),
    }


def test_each_direction_s_pdf_is_its_ticket(run_extractor):
    out = run_extractor("deutsche-bahn", "deutsche-bahn-two-tickets.eml")
    filed = tickets(out)
    assert set(filed) == {
        "deutsche-bahn-900000000002-2046-12-27.ticket.pdf",
        "deutsche-bahn-900000000002-2046-12-30.ticket.pdf",
    }
    assert all(body.startswith(b"%PDF") for body in filed.values())


def test_a_single_pdf_is_the_order_s_ticket(run_extractor):
    out = run_extractor("deutsche-bahn", "deutsche-bahn-night-train.eml")
    assert set(tickets(out)) == {"deutsche-bahn-aaaaaa-2040-03-14.ticket.pdf"}
