"""The state behind the workbench page: one simulation, its document reader and Band."""

from __future__ import annotations

import logging
import threading
from typing import Annotated

from fastapi import Depends, Request

from clearledger.agent.case import CaseFile, CaseStatus
from clearledger.config import Settings, build_memory
from clearledger.data.documents import render_invoice_text
from clearledger.data.generator import generate_world
from clearledger.data.world import World
from clearledger.domain.models import Invoice, Resolution
from clearledger.eval.past_bills import PastResult
from clearledger.integrations.band import BandBridge
from clearledger.integrations.band_client import BandClient
from clearledger.llm.draft import ExtractionError, draft_to_invoice
from clearledger.llm.extract import extract_invoice
from clearledger.llm.groq import GroqExtractor
from clearledger.simulation.session import Simulation

log = logging.getLogger(__name__)


class Workbench:
    """All mutable demo state, behind one lock (the demo is single-user)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.lock = threading.Lock()
        self.world: World = generate_world(settings.seed)
        self.extractor = (
            GroqExtractor(settings.groq_api_key, settings.groq_model, settings.groq_base_url)
            if settings.groq_api_key
            else None
        )
        self.demo_world = self.world
        self.sim = self._new_sim(self.world, settings.memory_backend)
        self.band: BandBridge | None = None
        if settings.band_api_key:
            self.band = BandBridge(
                BandClient(settings.band_api_key, settings.band_url), apply=self._apply_from_band
            )
            threading.Thread(target=self._start_band, args=[self.band], daemon=True).start()

    def _start_band(self, band: BandBridge) -> None:
        band.connect(self.settings.band_chat_id, self.settings.band_human_id)
        if band.ready:
            band.start()

    def _apply_from_band(
        self, invoice_id: str, exception_type: str, resolution: Resolution, by: str, note: str
    ) -> None:
        with self.lock:
            self.sim.human_resolve(invoice_id, exception_type, resolution, by, note)

    def escalate(self, case: CaseFile) -> None:
        """Send a case that needs a human to Band (in the background)."""
        if self.band and case.status is CaseStatus.NEEDS_REVIEW:
            self.band.later(self.band.escalate, case)

    @property
    def own(self) -> bool:
        """A company's own data is on the desk, not the demo's."""
        return self.world is not self.demo_world

    def _new_sim(self, world: World, backend: str) -> Simulation:
        memory = build_memory(self.settings, backend)
        memory.reset()
        return Simulation(
            world, memory, fetch_beliefs=memory.name == "hindsight", reader=self._read_document
        )

    def reset(self, backend: str | None) -> None:
        """Back to day 1 of the demo. A company's own data goes, with all that was learned."""
        self._start(self.demo_world, backend or self.sim.memory.name)

    def open_company(self, world: World, past: PastResult | None = None) -> None:
        if self.own:
            self.sim.restock(world)
            self.world = world
            if past:
                self.sim.start_with(past.bills, past.lessons)
        else:
            self._start(world, self.sim.memory.name, past)

    def _start(self, world: World, backend: str, past: PastResult | None = None) -> None:
        old = self.sim.memory
        sim = self._new_sim(world, backend)
        if past:
            sim.start_with(past.bills, past.lessons)
        self.sim = sim
        self.world = world
        old.close()
        if self.band:
            self.band.later(self.band.restarted)

    def _read_document(self, invoice: Invoice) -> tuple[Invoice, str]:
        """Render the invoice to text and read it back, as if it came from a PDF."""
        text = render_invoice_text(invoice, self.sim.books.vendor(invoice.vendor_id))
        try:
            draft, method = extract_invoice(text, self.extractor)
            return draft_to_invoice(draft, self.sim.books, invoice.id), method
        except ExtractionError as err:
            log.warning("could not read %s, using structured data: %s", invoice.id, err)
            return invoice, "structured"


class BenchHost:
    """Owns the workbench and builds it on first use."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._bench: Workbench | None = None

    def get(self) -> Workbench:
        with self._lock:  # two first visitors must not both build it: each build wipes the bank
            if self._bench is None:
                self._bench = Workbench(self._settings)
            return self._bench


def _current(request: Request) -> Workbench:
    return request.app.state.bench.get()


Bench = Annotated[Workbench, Depends(_current)]  # what a route asks for
