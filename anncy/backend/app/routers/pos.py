"""Configuration for the current customer-first Anncy register."""
from typing import Annotated
from fastapi import APIRouter, Depends, Header

from .. import core, domain as d
from ..core import current_user
from ..pos_catalogue import configuration
from ..services.company_catalogue import CompanyCreate, CompanyPrices, create_company, update_prices
from ..services import company_names, customer_branches as branches, ledger

router = APIRouter(tags=["POS"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)]


@router.get("/pos/configuration")
def pos_configuration(user=Depends(current_user)):
    return configuration(core.get_db())


@router.get("/pos/companies/{ident}/branches")
def company_branches(ident: d.Id, user=Depends(current_user)):
    return branches.customer_branches(ident, core.get_db())


@router.post("/pos/companies/{ident}/branches", status_code=201)
def add_company_branch(ident: d.Id, body: d.CustomerBranchName, idempotency_key: Key,
                       user=Depends(core.require_role("admin", "accountant"))):
    return ledger.execute(f"pos.company.branch.add:{ident}", body, user, idempotency_key, branches.add_branch(ident))


@router.post("/pos/companies/{ident}/branches/{branch_id}/edit")
def edit_company_branch(ident: d.Id, branch_id: d.Id, body: d.CustomerBranchEdit, idempotency_key: Key,
                        user=Depends(core.require_role("admin", "accountant"))):
    return ledger.execute(f"pos.company.branch.edit:{ident}:{branch_id}", body, user, idempotency_key,
                          branches.edit_branch(ident, branch_id))


@router.post("/pos/companies/{ident}/branches/{branch_id}/delete")
def delete_company_branch(ident: d.Id, branch_id: d.Id, body: d.RecordRevision, idempotency_key: Key,
                          user=Depends(core.require_role("admin", "accountant"))):
    return ledger.execute(f"pos.company.branch.delete:{ident}:{branch_id}", body, user, idempotency_key,
                          branches.delete_branch(ident, branch_id))


@router.post("/pos/companies", status_code=201)
def add_company(body: CompanyCreate,
                idempotency_key: Key,
                user=Depends(core.require_role("admin", "accountant"))):
    action = "pos.company.create"
    if not body.name_en or not body.name_ar:
        # Replays must work even if translation is temporarily unavailable.
        op_id = ledger.key(user["id"], action, idempotency_key)
        if core.get_db().collection("operations").document(op_id).get().exists:
            return ledger.execute(action, body, user, idempotency_key, create_company)
    prepared = company_names.complete_names(body)
    # The request hash uses the user's original names; translation is outside
    # the transaction and cannot change an original retry's request hash.
    return ledger.execute(action, body, user, idempotency_key, lambda work, _: create_company(work, prepared))


@router.post("/pos/companies/{ident}/prices")
def edit_company_prices(ident: d.Id, body: CompanyPrices,
                        idempotency_key: Key,
                        user=Depends(core.require_role("admin", "accountant"))):
    return ledger.execute(f"pos.company.prices:{ident}", body, user, idempotency_key, update_prices(ident))
