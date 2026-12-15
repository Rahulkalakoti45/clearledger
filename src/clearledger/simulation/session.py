"""Plays the synthetic world through the agent, one invoice at a time.

Used by both the eval (headless, the ground truth plays the clerk) and the web demo
(a person plays the clerk, or fast-forwards with "autopilot").
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from clearledger.agent.policy import Outcome, PolicyConfig
from clearledger.agent.precedents import AnalysisConfig
from clearledger.agent.service import ApAgent, CaseFile
from clearledger.data.generator import World
from clearledger.domain.models import Invoice, Resolution
from clearledger.memory.base import MemoryStore


@dataclass
class Simulation:
    world: World
    memory: MemoryStore
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    fetch_beliefs: bool = False
    # Optional document-reading step (e.g. render to text and extract with the LLM).
    # Returns the invoice as read plus the method used.
    reader: Callable[[Invoice], tuple[Invoice, str]] | None = None

    def __post_init__(self) -> None:
        self.books = self.world.books()
        self.agent = ApAgent(
            self.memory, self.books, self.analysis, self.policy, fetch_beliefs=self.fetch_beliefs
        )
        self.cursor = 0
        self.cases: list[CaseFile] = []
        self._learned_contracts: set[tuple[str, int]] = set()

    @property
    def done(self) -> bool:
        return self.cursor >= len(self.world.invoices)

    def step(self, *, autopilot: bool) -> CaseFile | None:
        """Process the next invoice. With `autopilot`, the ground truth answers escalations."""
        if self.done:
            return None
        invoice = self.world.invoices[self.cursor]
        self.cursor += 1
        self._learn_new_contracts(invoice.invoice_date)
        read_by = "structured"
        if self.reader is not None and not autopilot:  # fast-forward skips the LLM read
            invoice, read_by = self.reader(invoice)
        case = self.agent.process(invoice)
        case.read_by = read_by
        self.cases.append(case)
        if autopilot:
            for exc_case in case.exceptions:
                if exc_case.decision.outcome is Outcome.ESCALATED:
                    truth = self.world.expected(invoice.id, exc_case.exception.type)
                    self.agent.resolve(
                        case,
                        exc_case,
                        truth.resolution,
                        by=truth.clerk,
                        note=truth.note,
                        on=invoice.invoice_date,
                    )
        return case

    def run(self, *, on_case=None) -> list[CaseFile]:
        while not self.done:
            case = self.step(autopilot=True)
            if on_case and case:
                on_case(case, self)
        return self.cases

    def human_resolve(
        self, invoice_id: str, exception_type: str, resolution: Resolution, clerk: str, note: str
    ) -> CaseFile:
        case = self.case(invoice_id)
        exc_case = case.find(exception_type)
        self.agent.resolve(
            case, exc_case, resolution, by=clerk, note=note, on=case.invoice.invoice_date
        )
        return case

    def case(self, invoice_id: str) -> CaseFile:
        for case in self.cases:
            if case.invoice.id == invoice_id:
                return case
        raise KeyError(invoice_id)

    def _learn_new_contracts(self, today) -> None:
        for contract in self.world.contracts:
            key = (contract.vendor_id, contract.version)
            if contract.effective_from <= today and key not in self._learned_contracts:
                self.agent.learn_contract(contract)
                self._learned_contracts.add(key)
