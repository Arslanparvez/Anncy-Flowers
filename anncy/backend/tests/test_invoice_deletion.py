import pytest
from fastapi.testclient import TestClient

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger, statements
from app.services.reporting import KUWAIT


ADMIN = {"id": "invoice-admin", "role": "admin", "active": True, "access_mode": "mvp"}


@pytest.fixture
def setup(monkeypatch):
    db = MemoryDB()
    for module in (core, ledger, statements, operations):
        monkeypatch.setattr(module, "get_db", lambda: db)
    monkeypatch.setattr(ledger, "atomic", atomic)
    actor = ADMIN.copy()
    app.dependency_overrides[core.current_user] = lambda: actor
    try:
        with TestClient(app) as client:
            yield db, client, actor
    finally:
        app.dependency_overrides.pop(core.current_user, None)


def issue(key="invoice-delete-sale"):
    return ledger.execute("invoice.create", d.Sale(customer_id="anncy-trolley", payment_method="on_account",
        items=[d.SaleItem(product_id="trolley-rose-1", qty_milli=1000)]), ADMIN, key, ledger.sale)


def delete(client, invoice_id, key="invoice-delete-test", revision=0):
    return client.post(f"/invoices/{invoice_id}/delete", json={"expected_revision": revision, "reason": "Duplicate entry"},
                       headers={"Idempotency-Key": key})


@pytest.mark.parametrize("role", ["accountant", "user", "employee"])
def test_non_admin_cannot_delete_even_with_general_access_or_wildcard_permissions(setup, role):
    db, client, actor = setup
    invoice = issue()
    actor.update(role=role, permissions=["*"])
    assert client.get(f'/invoices/{invoice["id"]}').json()["deletable"] is False
    assert delete(client, invoice["id"]).status_code == 403
    assert not db.data[f'invoice_state/{invoice["id"]}'].get("deleted")
    assert not list(db.collection("invoice_deletions").stream())


def test_admin_delete_hides_invoice_reverses_balance_once_and_reuses_last_number(setup):
    db, client, _ = setup
    issued = issue()
    ident = issued["id"]
    path = f"/invoices/{ident}"
    source = db.data[f"invoices/{ident}"]
    day = source["created_at"].astimezone(KUWAIT).date()
    assert client.get(path).json()["deletable"] is True
    db.collection("invoice_receipts").document(ident).set({"invoice_id": ident, "customer_id": "anncy-trolley",
                                                         "file_id": "existing-proof"})

    deleted = delete(client, ident)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"id": ident, "number": "TRL#01", "status": "deleted"}
    assert delete(client, ident).json() == deleted.json()
    assert delete(client, ident, "delete-different-key").status_code == 409
    assert client.get(path).status_code == 404
    assert client.get(path + "/receipt-proof/download-url").status_code == 404
    assert client.post(path + "/receipt-proof", json={"file_id": "some-file"},
                       headers={"Idempotency-Key": "deleted-proof-test"}).status_code == 404
    assert client.get("/invoices", params={"start": str(day), "end": str(day)}).json()["items"] == []
    assert statements.company_invoices("anncy-trolley", day, day)["items"] == []
    statement = statements.statement("anncy-trolley", day, day)
    assert statement["closing_balance_fils"] == 0
    assert [(row["kind"], row["invoice_number"], row["invoice_deleted"]) for row in statement["rows"]] == [
        ("invoice", "TRL#01", True), ("cancellation", "TRL#01", True)]
    assert statement["rows"][0]["receipt_proof"] is None
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == 0
    assert db.data[f"invoices/{ident}"] == source
    assert db.data[f"invoice_deletions/{ident}"]["actor_uid"] == ADMIN["id"]
    assert db.data[f"invoice_deletions/{ident}"]["reason"] == "Duplicate entry"
    replacement = issue("invoice-after-deletion")
    assert replacement["number"] == "TRL#01"
    assert replacement["id"] != ident
    assert issue() == issued
    assert client.get(f'/invoices/{replacement["id"]}').status_code == 200


def test_admin_can_remove_a_cancelled_invoice_without_reversing_it_twice(setup):
    db, client, _ = setup
    ident = issue()["id"]
    ledger.execute(f"invoice.cancel:{ident}", d.Cancel(reason="Order cancelled"), ADMIN, "cancel-then-delete", ledger.cancellation(ident))
    cancellation = db.data[f"cancellations/{ident}"]
    assert delete(client, ident).status_code == 200
    assert db.data[f"cancellations/{ident}"] == cancellation
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == 0


def test_deleting_the_tail_reuses_highest_remaining_number_plus_one(setup):
    db, client, _ = setup
    db.collection("invoice_counters").document("customer:anncy-trolley").set({"last_value": 694})
    invoices = {number: issue(f"trolley-sale-{number}") for number in range(695, 702)}
    for number in (697, 699, 701, 696, 698):
        assert delete(client, invoices[number]["id"], f"delete-trolley-{number}").status_code == 200
    assert db.data["invoice_counters/customer:anncy-trolley"]["last_value"] == 700
    assert delete(client, invoices[700]["id"], "delete-trolley-700").status_code == 200
    assert db.data["invoice_counters/customer:anncy-trolley"]["last_value"] == 695
    assert issue("trolley-sale-replacement")["number"] == "TRL#696"


def test_next_sale_repairs_old_deletions_and_retains_configured_start(setup):
    db, client, _ = setup
    counter = db.collection("invoice_counters").document("customer:anncy-trolley")
    counter.set({"last_value": 695})
    first = issue("previous-sale-696")
    second = issue("previous-sale-697")
    assert delete(client, first["id"], "previous-delete-696").status_code == 200
    assert delete(client, second["id"], "previous-delete-697").status_code == 200
    counter.set({"last_value": 697})  # The old delete path left its counter here.
    assert issue("repair-deleted-suffix")["number"] == "TRL#696"


def test_rewind_keeps_cancelled_invoices_and_other_series_reserved(setup):
    db, client, _ = setup
    first = issue()
    second = issue("trolley-second-sale")
    ledger.execute(f'invoice.cancel:{first["id"]}', d.Cancel(reason="Order cancelled"), ADMIN,
                   "cancel-first-sale", ledger.cancellation(first["id"]))
    body = d.CashSell(description="Walk-in flowers", amount_fils=1000)
    cash = ledger.execute("invoice.create", body, ADMIN, "cash-first-sale", ledger.cash_sell)
    assert cash["number"] == "CS#01"
    assert delete(client, second["id"], "delete-second-sale").status_code == 200
    assert issue("trolley-third-sale")["number"] == "TRL#02"
    assert db.data["invoice_counters/cash-sell"]["last_value"] == 1
    assert delete(client, cash["id"], "delete-cash-sale").status_code == 200
    assert ledger.execute("invoice.create", body, ADMIN, "cash-next-sale", ledger.cash_sell)["number"] == "CS#01"


def test_admin_cannot_delete_a_stale_invoice_or_one_with_a_return(setup):
    db, client, _ = setup
    ident = issue()["id"]
    db.collection("invoices").document(ident).update({"revision": 1})
    assert delete(client, ident).status_code == 409
    db.collection("invoice_state").document(ident).update({"returned": {"trolley-rose-1": {"qty_milli": 1000}}})
    assert client.get(f"/invoices/{ident}").json()["deletable"] is False
    assert delete(client, ident, revision=1).status_code == 409
    assert not list(db.collection("invoice_deletions").stream())
