"""Routes for a company's own data: the example workbook, and loading a filled-in one."""

from __future__ import annotations

import base64
import binascii
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from clearledger.api.auth import Person, admins_only
from clearledger.api.errors import memory_unavailable
from clearledger.api.security import costly, steps
from clearledger.api.workbench import Bench
from clearledger.data import reader, tables
from clearledger.data.company import CompanyDataError, read_company
from clearledger.data.company_template import template
from clearledger.data.ocr import ScanError

router = APIRouter(prefix="/api/company")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class CompanyFile(BaseModel):
    name: str = Field(max_length=200)
    content: str = Field(max_length=5 * 1024 * 1024)  # base64


class CompanyFiles(BaseModel):
    files: Annotated[list[CompanyFile], Field(min_length=1, max_length=6)]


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
    """The first load starts an empty desk. A later one adds to it and forgets nothing."""
    read = [table for file in req.files for table in _tables_in(file)]
    with wb.lock:
        try:
            company = read_company(read, known=wb.world if wb.own else None)
        except CompanyDataError as err:
            raise HTTPException(422, str(err)) from err
        try:
            wb.open_company(company.world)
        except Exception as err:
            raise memory_unavailable(err) from err
        world = wb.world
    return {
        "vendors": len(world.vendors),
        "orders": len(world.purchase_orders),
        "contracts": len(world.contracts),
        "notes": company.notes,
    }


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
