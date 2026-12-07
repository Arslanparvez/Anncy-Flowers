from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse

from .. import domain as d
from ..core import current_user
from ..services import ledger
from ..services.statements import (statement, statement_workbook, company_accounts, company_invoices, company_returns,
                                   company_returnable_products, company_return_journal, company_return_receipt)

router = APIRouter(tags=["customer statements and payments"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)]


@router.get("/reports/company-accounts")
def company_account_totals(as_of: date, user=Depends(current_user)):
    del user
    return company_accounts(as_of)


@router.get("/company-invoices")
def invoices_for_company(customer_id: d.Id, start: date, end: date,
                         limit: int = Query(100, ge=1, le=200), after: d.Id | None = None,
                         user=Depends(current_user)):
    del user
    return company_invoices(customer_id, start, end, limit, after)


@router.get("/company-returns")
def returns_for_company(customer_id: d.Id, start: date, end: date,
                        limit: int = Query(100, ge=1, le=200), after: d.Id | None = None,
                        user=Depends(current_user)):
    del user
    return company_returns(customer_id, start, end, limit, after)


@router.get("/company-returns/journal")
def return_journal(customer_id: d.Id, start: date, end: date,
                   limit: int = Query(100, ge=1, le=200), after: d.Id | None = None, user=Depends(current_user)):
    return company_return_journal(customer_id, start, end, user, limit, after)


@router.get("/company-returns/{return_id}/receipt/download-url")
def return_receipt(return_id: d.Id, user=Depends(current_user)):
    return company_return_receipt(return_id, user)


@router.get("/reports/statement")
def account_statement(customer_id: d.Id, start: date, end: date, user=Depends(current_user)):
    del user
    return statement(customer_id, start, end)


@router.get("/company-returnable-products")
def returnable_products(customer_id: d.Id, date: date, user=Depends(current_user)):
    return company_returnable_products(customer_id, date, actor=user)


@router.post("/company-returns", status_code=201)
def record_company_return(body: d.CompanyReturn, idempotency_key: Key, user=Depends(current_user)):
    return ledger.execute("company.return", body, user, idempotency_key, ledger.company_return)


@router.post("/company-returns/standalone", status_code=201)
def record_standalone_company_return(body: d.StandaloneCompanyReturn, idempotency_key: Key, user=Depends(current_user)):
    return ledger.execute("company.return.standalone", body, user, idempotency_key, ledger.standalone_company_return)


@router.post("/company-returns/{return_id}/edit")
def edit_company_return(return_id: d.Id, body: d.StandaloneCompanyReturnEdit, idempotency_key: Key, user=Depends(current_user)):
    return ledger.execute(f"company.return.edit:{return_id}", body, user, idempotency_key,
                          ledger.edit_standalone_company_return(return_id))


@router.post("/company-returns/{return_id}/delete")
def delete_company_return(return_id: d.Id, body: d.RecordRevision, idempotency_key: Key, user=Depends(current_user)):
    return ledger.execute(f"company.return.delete:{return_id}", body, user, idempotency_key,
                          ledger.delete_standalone_company_return(return_id))


@router.get("/exports/statement.xlsx")
def export_statement(customer_id: d.Id, start: date, end: date, user=Depends(current_user)):
    del user
    data = statement(customer_id, start, end)
    return StreamingResponse(statement_workbook(data),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="anncy-statement.xlsx"', "Cache-Control": "no-store"})


@router.post("/customer-payments", status_code=201)
def customer_payment(body: d.CustomerPayment, idempotency_key: Key, user=Depends(current_user)):
    return ledger.execute("customer.payment", body, user, idempotency_key, ledger.customer_payment)


@router.get("/exports/statement.pdf")
def export_statement_pdf(customer_id: d.Id, start: date, end: date,
                          language: Literal["en", "ar"] = "en", user=Depends(current_user)):
    from ..services.statement_pdf import statement_pdf
    data = statement(customer_id, start, end)
    prefix = data["customer"].get("prefix") or "company"
    # Prefixes are generated/reserved by the application; exclude header characters.
    safe_prefix = "".join(char for char in prefix if char.isascii() and char.isalnum()) or "company"
    filename = f"ANNCY-SOA-{safe_prefix}-{start}-{end}.pdf"
    return StreamingResponse(statement_pdf(data, language), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})
