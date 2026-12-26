"""Request bodies, validated before any route runs."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from clearledger.agent.case import AGENT_NAME
from clearledger.domain.models import Resolution


def _not_the_agent(name: str) -> str:
    # The agent's own decisions are weighed and reported differently from a person's.
    if name.casefold() == AGENT_NAME.casefold():
        raise ValueError("this name is reserved for the agent")
    return name


ClerkName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
    AfterValidator(_not_the_agent),
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class StepRequest(BaseModel):
    count: int = Field(1, ge=1, le=100)
    autopilot: bool = False


class ResolveRequest(BaseModel):
    exception_type: str = Field(max_length=40)
    resolution: Resolution
    clerk: ClerkName = "Priya Sharma"
    note: Reason


class AskRequest(BaseModel):
    question: Reason
    vendor_id: str | None = Field(None, max_length=40)


class FraudReport(BaseModel):
    clerk: ClerkName = "Priya Sharma"


class ResetRequest(BaseModel):
    memory: Literal["hindsight", "local", "none"] | None = None


class AttackRequest(BaseModel):
    trick: str = Field(max_length=40)
    vendor_id: str = Field(max_length=40)
    amount: float | None = Field(None, gt=0)
