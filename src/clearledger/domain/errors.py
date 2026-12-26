"""Refusals that are part of the business rules, not faults."""


class ForbiddenDecision(ValueError):
    """A decision that no one may make, whoever asks."""
