"""Routes for a company's own data: the example workbook, loading a filled-in one, and the test
on bills the company has already dealt with."""

from __future__ import annotations

import base64
import binascii
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from clearledger.api.auth import Person, admins_only
from clearledger.api.errors import memory_unavailable
from clearledger.api.past_views import report_view
from clearledger.api.security import costly, steps
from clearledger.api.workbench import Bench
from clearledger.data import reader, tables
from clearledger.data.company import CompanyDataError, read_company
from clearledger.data.company_template import example_tables, template
from clearledger.data.ocr import ScanError
from clearledger.eval.past_bills import try_on_past_bills

router = APIRouter(prefix="/api/company")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CompanyFile(BaseModel):
    name: str = Field(max_length=200)
    content: str = Field(max_length=5 * 1024 * 1024)  # base64


class CompanyFiles(BaseModel):
    files: Annotated[list[CompanyFile], Field(min_length=1, max_length=6)]
    # The person has seen the report on past bills, or agreed to clear the demo: go ahead.
    keep: bool = False


def _private_site_only(wb: Bench, person: Person) -> None:
    """The public demo is one desk shared by every visitor. Real data must never land there."""
    if person is None and not wb.settings.own_data:
        raise HTTPException(
            403,
            "This demo is shared by everyone who visits it, so company data cannot be loaded "
            "here. Run ClearLedger on your own computer, or on a site with sign-in.",
        )


@router.get("/template.xlsx", dependencies=[Depends(steps)])
def example_workbook() -> Response:
    disposition = {"Content-Disposition": 'attachment; filename="clearledger-company.xlsx"'}
    return Response(template(), media_type=XLSX, headers=disposition)


@router.post("", dependencies=[admins_only, Depends(_private_site_only), Depends(costly)])
def load_company(wb: Bench, req: CompanyFiles) -> dict:
    """The first load starts an empty desk. A later one adds to it and forgets nothing.

    A file with past bills changes nothing until it comes back with `keep`."""
    read = [table for file in req.files for table in _tables_in(file)]
    with wb.lock:
        try:
            company = read_company(read, known=wb.world if wb.own else None)
        except CompanyDataError as err:
            raise HTTPException(422, str(err)) from err
        past = try_on_past_bills(company.world, company.past) if company.past else None
        if past and not req.keep:
            can_start = bool(company.world.purchase_orders)  # new bills are checked against them
            return {"report": report_view(past), "notes": company.notes, "can_start": can_start}
        if not wb.own and wb.sim.cases and not req.keep:
            return {"confirm": "This clears the demo and what it has learned. Continue?"}
        try:
            wb.open_company(company.world, past)
        except Exception as err:
            raise memory_unavailable(err) from err
        world = wb.world
    return {
        "vendors": len(world.vendors),
        "orders": len(world.purchase_orders),
        "contracts": len(world.contracts),
        "learned": len(past.lessons) if past else 0,
        "notes": company.notes,
    }


@router.get("/example-report", dependencies=[Depends(steps)])
def example_report() -> dict:
    """The test on the made-up bills of the example workbook. Safe on a shared demo."""
    company = read_company(example_tables())
    result = try_on_past_bills(company.world, company.past)
    return {"report": report_view(result), "notes": company.notes, "example": True}


def _tables_in(file: CompanyFile) -> list[tables.Table]:
    try:
        data = base64.b64decode(file.content, validate=True)
        if tables.is_workbook(data):
            return [tables.Table(name, rows) for name, rows in reader.read_tables(data)]
        return [tables.Table(file.name, tables.read_csv(data))]
    except binascii.Error as err:
        raise HTTPException(422, f"{file.name}: this file did not arrive whole.") from err
    except reader.ReaderBusy as err:
        raise HTTPException(503, str(err)) from err
    except (tables.TableError, ScanError) as err:
        raise HTTPException(422, f"{file.name}: {err}") from err
