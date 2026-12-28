"""How AP knowledge is written to memory.

Every human (or confirmed agent) decision becomes one *experience* memory: readable prose
for Hindsight's fact extraction and `reflect`, plus tags for scoping and metadata so the
agent can reason over precedents with exact numbers instead of re-parsing text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from clearledger.domain.models import Contract, ExceptionType, Resolution, Vendor

AGENT_NAME = "ClearLedger agent"  # `decided_by` on what the agent decided alone


def end_of_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59))


def vendor_tag(vendor_id: str) -> str:
    return f"vendor:{vendor_id}"


def exception_tag(exception_type: ExceptionType | str) -> str:
    return f"exception:{exception_type}"


def resolution_document_id(invoice_id: str, exception_type: ExceptionType | str) -> str:
    return f"resolution:{invoice_id}:{exception_type}"


@dataclass(frozen=True)
class ResolutionRecord:
    invoice_id: str
    invoice_number: str
    vendor_id: str
    vendor_name: str
    exception_type: ExceptionType
    resolution: Resolution
    variance_pct: float
    amount_at_risk: float
    contract_version: int
    decided_on: date
    decided_by: str
    note: str
    summary: str

    @property
    def document_id(self) -> str:
        return resolution_document_id(self.invoice_id, self.exception_type)

    @property
    def by_agent(self) -> bool:
        return self.decided_by == AGENT_NAME

    def tags(self) -> list[str]:
        return [vendor_tag(self.vendor_id), exception_tag(self.exception_type)]

    def content(self) -> str:
        verb = {
            Resolution.APPROVE: "approved",
            Resolution.HOLD: "put on hold",
            Resolution.DISPUTE: "disputed",
            Resolution.BLOCK: "blocked",
        }[self.resolution]
        return (
            f"On {self.decided_on.isoformat()}, {self.decided_by} {verb} a "
            f"{self.exception_type.value} exception on invoice {self.invoice_number} from vendor "
            f"{self.vendor_name} ({self.vendor_id}). Issue: {self.summary}. Variance "
            f"{self.variance_pct:.2f}%, Rs {self.amount_at_risk:,.2f} at risk, under contract "
            f"version {self.contract_version}. Reason given: {self.note}"
        )

    def metadata(self) -> dict[str, str]:
        return {
            "kind": "resolution",
            "invoice_id": self.invoice_id,
            "invoice_number": self.invoice_number,
            "vendor_id": self.vendor_id,
            "vendor_name": self.vendor_name,
            "exception_type": self.exception_type.value,
            "resolution": self.resolution.value,
            "variance_pct": f"{self.variance_pct:.4f}",
            "amount_at_risk": f"{self.amount_at_risk:.2f}",
            "contract_version": str(self.contract_version),
            "decided_on": self.decided_on.isoformat(),
            "decided_by": self.decided_by,
            "note": self.note,
            "summary": self.summary,
        }

    def memory(self) -> dict[str, Any]:
        """The decision as `MemoryStore.retain` takes it."""
        return {
            "content": self.content(),
            "document_id": self.document_id,
            "tags": self.tags(),
            "metadata": self.metadata(),
            "timestamp": end_of_day(self.decided_on),
            "context": "Accounts payable exception resolution",
        }

    @classmethod
    def from_metadata(cls, md: dict[str, str]) -> ResolutionRecord | None:
        if md.get("kind") != "resolution":
            return None
        try:
            return cls(
                invoice_id=md["invoice_id"],
                invoice_number=md["invoice_number"],
                vendor_id=md["vendor_id"],
                vendor_name=md["vendor_name"],
                exception_type=ExceptionType(md["exception_type"]),
                resolution=Resolution(md["resolution"]),
                variance_pct=float(md["variance_pct"]),
                amount_at_risk=float(md["amount_at_risk"]),
                contract_version=int(md["contract_version"]),
                decided_on=date.fromisoformat(md["decided_on"]),
                decided_by=md["decided_by"],
                note=md["note"],
                summary=md["summary"],
            )
        except (KeyError, ValueError):
            return None


def contract_content(vendor: Vendor, contract: Contract) -> str:
    freight = "includes freight" if contract.freight_included else "does not mention freight"
    prices = ", ".join(f"{sku} at Rs {p:,.2f}" for sku, p in sorted(contract.unit_prices.items()))
    return (
        f"Contract version {contract.version} with {vendor.name} ({vendor.id}) took effect on "
        f"{contract.effective_from.isoformat()}. It {freight}. Agreed prices: {prices}. "
        f"{contract.notes}"
    ).strip()


def contract_document_id(contract: Contract) -> str:
    return f"contract:{contract.vendor_id}:v{contract.version}"
