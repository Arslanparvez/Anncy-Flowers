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


def test_admin_delete_hides_invoice_reverses_balance_once_and_keeps_number_reserved(setup):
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
    assert issue("invoice-after-deletion")["number"] == "TRL#02"


def test_admin_can_remove_a_cancelled_invoice_without_reversing_it_twice(setup):
    db, client, _ = setup
    ident = issue()["id"]
    ledger.execute(f"invoice.cancel:{ident}", d.Cancel(reason="Order cancelled"), ADMIN, "cancel-then-delete", ledger.cancellation(ident))
    cancellation = db.data[f"cancellations/{ident}"]
    assert delete(client, ident).status_code == 200
    assert db.data[f"cancellations/{ident}"] == cancellation
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == 0


def test_admin_cannot_delete_a_stale_invoice_or_one_with_a_return(setup):
    db, client, _ = setup
    ident = issue()["id"]
    db.collection("invoices").document(ident).update({"revision": 1})
    assert delete(client, ident).status_code == 409
    db.collection("invoice_state").document(ident).update({"returned": {"trolley-rose-1": {"qty_milli": 1000}}})
    assert client.get(f"/invoices/{ident}").json()["deletable"] is False
    assert delete(client, ident, revision=1).status_code == 409
    assert not list(db.collection("invoice_deletions").stream())
