from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from clearledger.api.app import create_app
from clearledger.api.auth import sign_ins
from clearledger.api.security import costly, steps
from clearledger.api.workbench import Workbench
from clearledger.config import Settings
from clearledger.data.generator import generate_world
from clearledger.data.world import World
from clearledger.domain.books import Books
from clearledger.domain.models import (
    Contract,
    GoodsReceipt,
    Invoice,
    LineItem,
    PurchaseOrder,
    Vendor,
)

VENDOR = Vendor(
    id="V99", name="Test Traders", gstin="36AAXYT1234A1Z5", state="Telangana", category="Test"
)
TODAY = date(2026, 10, 1)


@pytest.fixture(scope="session")
def world() -> World:
    return generate_world(7)


def offline(**changes) -> Settings:
    """Settings that never reach the network, whatever the environment says."""
    plain = Settings(
        memory_backend="local",
        hindsight_url="",
        hindsight_api_key=None,
        bank_id="test",
        groq_api_key=None,
        groq_model="",
        groq_base_url="",
        seed=7,
    )
    return replace(plain, **changes)


@pytest.fixture
def client() -> TestClient:
    """A browser on a site of its own."""
    return TestClient(create_app(offline()), raise_server_exceptions=False)


def bench_of(client: TestClient) -> Workbench:
    return client.app.state.bench.get()


def make_books(
    *,
    freight_included: bool = False,
    received: float = 100,
    extra_contracts: list[Contract] | None = None,
) -> Books:
    contract = Contract(
        vendor_id="V99",
        version=1,
        effective_from=date(2026, 1, 1),
        unit_prices={"BOX": 40.0},
        freight_included=freight_included,
    )
    po = PurchaseOrder(
        po_number="PO-1",
        vendor_id="V99",
        issued_on=date(2026, 9, 25),
        lines=[
            LineItem(
                sku="BOX", description="Box", hsn="4819", qty=100, unit_price=40.0, gst_rate=18.0
            )
        ],
    )
    grn = GoodsReceipt(
        grn_number="GRN-1",
        po_number="PO-1",
        received_on=date(2026, 9, 30),
        quantities={"BOX": received},
    )
    return Books([VENDOR], [contract, *(extra_contracts or [])], [po], [grn])


def make_invoice(
    *,
    number: str = "INV-1",
    price: float = 40.0,
    qty: float = 100,
    freight: float = 0.0,
    gst: float = 18.0,
    gstin: str | None = None,
    on: date = TODAY,
    id_: str | None = None,
) -> Invoice:
    line = LineItem(
        sku="BOX", description="Box", hsn="4819", qty=qty, unit_price=price, gst_rate=gst
    )
    tax = round(line.amount * gst / 100, 2)
    return Invoice(
        id=id_ or f"V99-{number}",
        invoice_number=number,
        vendor_id="V99",
        vendor_gstin=gstin or VENDOR.gstin,
        po_number="PO-1",
        invoice_date=on,
        lines=[line],
        freight=freight,
        cgst=tax / 2,
        sgst=tax / 2,
    )


@pytest.fixture(autouse=True)
def fresh_rate_limit():
    costly.reset()
    steps.reset()
    sign_ins.reset()
