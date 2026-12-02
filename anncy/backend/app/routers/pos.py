"""Configuration for the current customer-first Anncy register."""
from typing import Annotated
from fastapi import APIRouter, Depends, Header

from .. import core, domain as d
from ..core import current_user
from ..pos_catalogue import configuration
from ..services.company_catalogue import CompanyCreate, CompanyPrices, create_company, update_prices

router = APIRouter(tags=["POS"])


@router.get("/pos/configuration")
def pos_configuration(user=Depends(current_user)):
    return configuration(core.get_db())


@router.post("/pos/companies", status_code=201)
def add_company(body: CompanyCreate,
                idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)],
                user=Depends(current_user)):
    from ..services import ledger
    return ledger.execute("pos.company.create", body, user, idempotency_key, create_company)


@router.post("/pos/companies/{ident}/prices")
def edit_company_prices(ident: d.Id, body: CompanyPrices,
                        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)],
                        user=Depends(current_user)):
    from ..services import ledger
    return ledger.execute(f"pos.company.prices:{ident}", body, user, idempotency_key, update_prices(ident))
