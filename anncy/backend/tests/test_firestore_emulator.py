"""Opt-in real SDK contention test. Never targets a non-emulator database."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest

pytestmark = pytest.mark.skipif(not os.getenv("FIRESTORE_EMULATOR_HOST"), reason="Firestore emulator is not running/configured")


def test_firestore_retries_counter_and_stock_atomically(monkeypatch):
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore_v1 import Client
    from app import domain as d
    from app.services import ledger as l
    # Each run uses a new synthetic emulator-only project to avoid existing fixtures.
    project = "demo-anncy-test-"+uuid.uuid4().hex[:12]
    db = Client(project=project, credentials=AnonymousCredentials())
    monkeypatch.setattr(l,"get_db",lambda:db)
    db.collection("warehouses").document("w").set({"active":True})
    db.collection("channels").document("c").set({"name_en":"Fictional supply","group":"wholesale","active":True})
    db.collection("branches").document("b").set({"name_en":"Fictional branch","channel_id":"c","warehouse_id":"w","active":True})
    db.collection("customers").document("co").set({"name_en":"Fictional company","prefix":"TEST","active":True})
    db.collection("invoice_prefixes").document("TEST").set({"customer_id":"co"})
    db.collection("products").document("p").set({"name_en":"Fictional bouquet","barcode":"99123","kind":"finished","price_fils":1500,"active":True})
    db.collection("inventory_balances").document(l.key("w","p")).set({"product_id":"p","warehouse_id":"w","qty_milli":30000,"value_fils":15000})
    actor={"id":"fictional-emulator-user","access_mode":"mvp"}
    body=d.Sale(channel_id="c",branch_id="b",customer_id="co",payment_method="cash",items=[d.SaleItem(product_id="p",qty_milli=1000)])
    def create(n):
        # A caller retries any exhausted contention attempt with the same key.
        from fastapi import HTTPException
        for _ in range(5):
            try: return l.execute("invoice.create",body,actor,f"emulator-{n}",l.sale)
            except HTTPException as error:
                if error.status_code!=503: raise
        raise AssertionError("Transaction contention retries exhausted")
    with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(create,list(range(10))*2))
    assert len({result["id"] for result in results})==10
    assert {result["number"] for result in results}=={f"TEST#{n:02d}" for n in range(1,11)}
    assert db.collection("inventory_balances").document(l.key("w","p")).get().to_dict()["qty_milli"]==20000
