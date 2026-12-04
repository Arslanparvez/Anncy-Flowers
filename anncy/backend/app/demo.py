"""Run explicitly: uvicorn app.demo:app --host 127.0.0.1 --port 8010.

Fictional, volatile demonstration only. The normal app.main startup never imports
this module and always requires Firebase. No R2 or platform calls are simulated.
"""
from datetime import datetime, timezone
from fastapi import HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from . import core, domain as d
from .demo_store import MemoryDB, atomic
from .fixtures import seed
from .main import app
from .routers import catalog, operations, products, reporting
from .services import ledger
from .services.customer_branches import seed_customer_branches
from .services import reporting as report_service
from .services import statements as statement_service

app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:4210"],
                   allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])

db = MemoryDB()
seed(db)
core.get_db = lambda: db
for module in (catalog, operations, products, reporting, ledger, report_service, statement_service):
    module.get_db = lambda: db
ledger.atomic = atomic
seed_customer_branches(db, apply=True)
actor = {"id": "fictional-demo-user", "name": "Demo Florist", "email": "demo@example.invalid", "role": "employee", "active": True,
         "access_mode": "mvp", "permissions": [], "branch_ids": [], "channel_ids": []}


def demo_identity(request: Request):
    if request.headers.get("Authorization") != "Bearer local-fictional-demo":
        raise HTTPException(401, "Local demonstration sign-in required")
    return actor


app.dependency_overrides[core.current_user] = demo_identity


@app.middleware("http")
async def loopback_only(request, call_next):
    if request.client and request.client.host not in {"127.0.0.1", "::1", "testclient"}:
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Demonstration is restricted to loopback"}, status_code=403)
    response = await call_next(request)
    response.headers["X-ANNCY-Mode"] = "fictional-volatile-demo"
    return response


today = datetime.now(timezone.utc).date().isoformat()
ledger.execute("purchase.receive", d.Purchase(supplier_id="demo-grower", warehouse_id="main", supplier_reference="DEMO-OPENING", date=today,
    items=[d.PurchaseItem(product_id="joori-stem", qty_milli=500000, unit_cost_fils=100),
           d.PurchaseItem(product_id="baby-bunch", qty_milli=50000, unit_cost_fils=800),
           d.PurchaseItem(product_id="krez-bunch", qty_milli=50000, unit_cost_fils=700)]), actor, "demo-purchase", ledger.purchase)
for product, quantity in (("joori-bouquet", 20000), ("joori-single", 40000), ("baby-bouquet", 15000), ("krez-bouquet", 15000)):
    ledger.execute("inventory.produce", d.Produce(warehouse_id="main", product_id=product, qty_milli=quantity), actor, "demo-"+product, ledger.production)
for channel, customer in (("store", None), ("trolley", "green-leaf"), ("whatsapp", None)):
    ledger.execute("invoice.create", d.Sale(channel_id=channel, branch_id=channel+"-demo", customer_id=customer,
        payment_method="cash", items=[d.SaleItem(product_id="joori-bouquet", qty_milli=1000)]), actor, "demo-sale-"+channel, ledger.sale)

# Explicit fictional receivable for the statement walkthrough. No live data.
ledger.execute("invoice.create", d.Sale(channel_id="trolley", branch_id="trolley-demo", customer_id="green-leaf",
    payment_method="on_account", po_number="PO-DEMO-2026", items=[d.SaleItem(product_id="joori-single", qty_milli=3000)]),
    actor, "demo-credit-sale", ledger.sale)
ledger.execute("customer.payment", d.CustomerPayment(customer_id="green-leaf", amount_fils=750, kind="receipt",
    payment_method="bank_transfer", date=today, reference="DEMO-BANK-001", reason="Fictional customer payment for statement walkthrough"),
    actor, "demo-customer-receipt", ledger.customer_payment)
