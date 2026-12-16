"""Uploading real documents, and the vendor dossier built from memory."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from clearledger.agent.dossier import AUTONOMOUS, build_dossier
from clearledger.data.pdf import pdf_to_text, text_to_pdf
from clearledger.memory.local_store import LocalMemory
from clearledger.simulation.session import Simulation


@pytest.fixture()
def client(monkeypatch):
    from clearledger.api import app as app_module
    from clearledger.config import Settings

    settings = Settings(
        memory_backend="local",
        hindsight_url="",
        hindsight_api_key=None,
        bank_id="t",
        groq_api_key=None,
        groq_model="m",
        groq_base_url="",
        seed=7,
    )
    monkeypatch.setattr(app_module, "settings", settings)
    monkeypatch.setattr(app_module, "_bench", None)
    return TestClient(app_module.app)


def upload(client, data: bytes):
    return client.post(
        "/api/invoices/upload", content=data, headers={"Content-Type": "application/octet-stream"}
    )


def test_pdf_writer_output_is_readable():
    text = "TAX INVOICE\nLine with (brackets) and \\ backslash"
    assert (
        pdf_to_text(text_to_pdf(text)).splitlines()[1].strip()
        == "Line with (brackets) and \\ backslash"
    )


def test_uploaded_sample_is_decided_and_leaves_the_queue(client):
    sample = client.get("/api/samples").json()[3]
    pdf = client.get(f"/api/samples/{sample['invoice_id']}.pdf")
    assert pdf.headers["content-type"] == "application/pdf"

    case = upload(client, pdf.content).json()
    assert case["invoice_id"] == sample["invoice_id"]
    assert case["read_by"] == "parser"  # no GROQ_API_KEY in tests
    assert "TAX INVOICE" in case["extracted_text"]
    remaining = [s["invoice_id"] for s in client.get("/api/samples").json()]
    assert sample["invoice_id"] not in remaining

    # the normal flow later skips it instead of processing it twice
    processed = client.post("/api/step", json={"count": 10, "autopilot": True}).json()["processed"]
    assert sample["invoice_id"] not in [p["invoice_id"] for p in processed]


def test_uploading_the_same_invoice_twice_is_blocked_as_duplicate(client):
    sample = client.get("/api/samples").json()[0]
    pdf = client.get(f"/api/samples/{sample['invoice_id']}.pdf").content
    upload(client, pdf)
    again = upload(client, pdf).json()
    assert [e["type"] for e in again["exception_cases"]] == ["DUPLICATE"]
    assert again["exception_cases"][0]["final"] == "BLOCK"


def test_edited_invoice_is_caught(client):
    sample = next(s for s in client.get("/api/samples").json() if s["hint"] == "clean")
    text = pdf_to_text(client.get(f"/api/samples/{sample['invoice_id']}.pdf").content)
    marker = "GRAND TOTAL (INR)"
    head, _, _ = text.partition(marker)
    # add freight the PO never mentioned, and fix up the total so it still adds up
    lines = [ln for ln in head.splitlines() if ln.strip()]
    subtotal = next(float(ln.split()[-1].replace(",", "")) for ln in lines if "Sub-total" in ln)
    taxes = sum(
        float(ln.split()[-1].replace(",", ""))
        for ln in lines
        if ln.split()[0] in {"CGST", "SGST", "IGST"}
    )
    edited = (
        head
        + "Freight & forwarding"
        + " " * 50
        + "1,000.00\n"
        + marker
        + " " * 50
        + f"{subtotal + taxes + 1000:,.2f}\n"
    )
    case = upload(client, edited.encode()).json()
    assert "FREIGHT_CHARGE" in [e["type"] for e in case["exception_cases"]]


def test_unknown_po_and_garbage_need_manual_entry(client):
    sample = client.get("/api/samples").json()[0]
    text = pdf_to_text(client.get(f"/api/samples/{sample['invoice_id']}.pdf").content)
    assert upload(client, text.replace("PO-DFF-", "PO-XXX-").encode()).status_code == 422
    assert upload(client, b"hello, this is not an invoice").status_code == 422
    assert upload(client, b"").status_code == 400


def test_dossier_shows_autonomy_and_stale_history(world):
    sim = Simulation(world, LocalMemory())
    sim.run()
    last_day = world.invoices[-1].invoice_date
    oils = build_dossier(sim.memory, sim.books, "V02", last_day)
    [price] = oils["types"]
    assert price["exception_type"] == "PRICE_VARIANCE"
    assert price["status"] == AUTONOMOUS
    assert "rounds" in price["habit"]

    packaging = build_dossier(sim.memory, sim.books, "V01", last_day)
    freight = next(t for t in packaging["types"] if t["exception_type"] == "FREIGHT_CHARGE")
    assert any(d["stale"] for d in freight["decisions"])
    assert not freight["decisions"][-1]["stale"]
    assert [c["version"] for c in packaging["contracts"]] == [1, 2]


def test_dossier_and_playbook_endpoints(client):
    client.post("/api/step", json={"count": 80, "autopilot": True})
    dossier = client.get("/api/vendors/V05/dossier").json()
    assert dossier["totals"]["decisions"] > 0
    assert "Deccan Cold Chain" in client.get("/api/vendors/V05/playbook").json()["text"]
    assert client.get("/api/vendors/NOPE/dossier").status_code == 404


def test_overcharged_copy_is_escalated_outside_learned_range(client):
    client.post("/api/step", json={"count": 84, "autopilot": True})
    sample = next(
        s for s in client.get("/api/samples").json() if s["vendor"].startswith("Godavari")
    )
    pdf = client.get(f"/api/samples/{sample['invoice_id']}.pdf", params={"overcharge": True})
    [price] = upload(client, pdf.content).json()["exception_cases"]
    assert price["type"] == "PRICE_VARIANCE"
    assert price["decision"]["outcome"] == "ESCALATED"
    assert "OUTSIDE_LEARNED_RANGE" in price["decision"]["flags"]


def test_case_view_carries_every_stale_precedent(client):
    """The contract-change story depends on showing all 14 outdated approvals, not a page."""
    while True:
        batch = client.post("/api/step", json={"count": 10, "autopilot": True}).json()["processed"]
        hit = next((c for c in batch if c["invoice_number"] == "SVP/26-27/428"), None)
        if hit or not batch:
            break
    assert "STALE_PRECEDENTS" in hit["flags"]
    [freight] = client.get(f"/api/cases/{hit['invoice_id']}").json()["exception_cases"]
    assert sum(p["stale"] for p in freight["precedents"]) == 14
