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
from clearledger.integrations.band import BandBridge, BandClient
from clearledger.llm.extract import (
    ExtractionError,
    GroqExtractor,
    draft_to_invoice,
    extract_invoice,
)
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
        self.sim = self._new_sim(settings.memory_backend)
        self.band: BandBridge | None = None
        if settings.band_api_key:
            self.band = BandBridge(
                BandClient(settings.band_api_key, settings.band_url), apply=self._apply_from_band
            )
            threading.Thread(target=self._start_band, daemon=True).start()

    def _start_band(self) -> None:
        self.band.connect(self.settings.band_chat_id, self.settings.band_human_id)
        if self.band.ready:
            self.band.start()

    def _apply_from_band(
        self, invoice_id: str, exception_type: str, resolution: Resolution, by: str, note: str
    ) -> None:
        with self.lock:
            self.sim.human_resolve(invoice_id, exception_type, resolution, by, note)

    def escalate(self, case: CaseFile) -> None:
        """Send a case that needs a human to Band (in the background)."""
        if self.band and case.status is CaseStatus.NEEDS_REVIEW:
            self.band.later(self.band.escalate, case)

    def _new_sim(self, backend: str) -> Simulation:
        memory = build_memory(self.settings, backend)
        memory.reset()
        return Simulation(
            self.world, memory, fetch_beliefs=memory.name == "hindsight", reader=self._read_document
        )

    def reset(self, backend: str | None) -> None:
        old = self.sim.memory
        self.sim = self._new_sim(backend or old.name)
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


def _current(request: Request) -> Workbench:
    return request.app.state.bench()


Bench = Annotated[Workbench, Depends(_current)]  # what a route asks for
