"""Tests for the pretix ticket-download extractor."""

from __future__ import annotations


def test_ticket_download_emits_reservation_and_tickets(run_extractor):
    out = run_extractor("pretix", "pretix-ticket-download.eml")
    assert set(out) == {
        "pretix-ex25-TESTID1234.reservation.json",
        "pretix-ex25-TESTID1234.ticket.pdf",
        "pretix-ex25-TESTID1234.ticket.pkpass",
    }
    assert out["pretix-ex25-TESTID1234.reservation.json"] == {
        "@context": "https://schema.org",
        "@type": "EventReservation",
        "reservationNumber": "pretix-ex25-TESTID1234",
        "reservationFor": {
            "@type": "Event",
            "name": "Example Hackers Meetup",
            "startDate": "2026-12-27",
            "endDate": "2026-12-30",
            "location": {
                "@type": "Place",
                "name": "Example Conference Centre, Exampleville",
            },
        },
        "provider": {"@type": "Organization", "name": "pretix"},
    }
    pdf = out["pretix-ex25-TESTID1234.ticket.pdf"]
    assert isinstance(pdf, bytes)
    assert pdf.startswith(b"%PDF")
    pkpass = out["pretix-ex25-TESTID1234.ticket.pkpass"]
    assert isinstance(pkpass, bytes)
    assert pkpass.startswith(b"PK")
