"""Generate the 90-day world from a seed. The same seed always gives the same world."""

from __future__ import annotations

from clearledger.data.vendors import VENDORS
from clearledger.data.world import World, WorldBuilder


def generate_world(seed: int = 7) -> World:
    builder = WorldBuilder(seed)
    for add_vendor in VENDORS:
        add_vendor(builder)
    builder.invoices.sort(key=lambda inv: (inv.invoice_date, inv.vendor_id, inv.id))
    return World(
        builder.vendors,
        builder.contracts,
        builder.pos,
        builder.grns,
        builder.invoices,
        builder.truth,
    )
