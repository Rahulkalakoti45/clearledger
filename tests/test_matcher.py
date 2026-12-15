from __future__ import annotations

import pytest
from conftest import make_books, make_invoice

from clearledger.domain.models import ExceptionType
from clearledger.matching.matcher import match_invoice


def types(exceptions):
    return [e.type for e in exceptions]


def test_clean_invoice_matches_straight_through():
    assert match_invoice(make_invoice(), make_books()) == []


def test_price_above_contract_is_flagged_with_variance_and_rupees():
    [exc] = match_invoice(make_invoice(price=41.0), make_books())
    assert exc.type is ExceptionType.PRICE_VARIANCE
    assert exc.variance_pct == pytest.approx(2.5)
    assert exc.amount_at_risk == pytest.approx(100.0)


def test_price_noise_below_tolerance_is_ignored():
    assert match_invoice(make_invoice(price=40.01), make_books()) == []


def test_billing_more_than_received_is_a_quantity_mismatch():
    [exc] = match_invoice(make_invoice(), make_books(received=75))
    assert exc.type is ExceptionType.QTY_MISMATCH
    assert exc.amount_at_risk == pytest.approx(25 * 40.0)


def test_freight_reports_whether_contract_includes_it():
    [exc] = match_invoice(make_invoice(freight=80), make_books(freight_included=True))
    assert exc.type is ExceptionType.FREIGHT_CHARGE
    assert exc.details["freight_included"] == "True"
    assert exc.variance_pct == pytest.approx(2.0)


def test_wrong_gst_rate_for_hsn_is_flagged():
    [exc] = match_invoice(make_invoice(gst=12.0), make_books())
    assert exc.type is ExceptionType.TAX_RATE_MISMATCH


def test_gstin_not_on_vendor_master_is_flagged():
    [exc] = match_invoice(make_invoice(gstin="27AAXYT1234A1Z9"), make_books())
    assert exc.type is ExceptionType.GSTIN_MISMATCH


def test_duplicate_suppresses_every_other_check():
    books = make_books()
    first = make_invoice()
    books.record_invoice(first)
    again = make_invoice(price=99.0, id_="V99-INV-1-resubmitted")
    assert types(match_invoice(again, books)) == [ExceptionType.DUPLICATE]


def test_generated_world_produces_exactly_the_labelled_exceptions(world):
    books = world.books()
    found = set()
    for invoice in world.invoices:
        found |= {f"{invoice.id}:{e.type.value}" for e in match_invoice(invoice, books)}
        books.record_invoice(invoice)
    assert found == set(world.truth)
