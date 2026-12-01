from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.fixtures import seed
from app.main import app
from app.routers import catalog, operations, products, reporting
from app.services import ledger as l, reporting as r
from app.services.xlsx import workbook

ACTOR = {"id": "test-florist", "role": "employee", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    db = MemoryDB()
    seed(db)
    for module in (core, l, r, catalog, operations, products, reporting):
        monkeypatch.setattr(module, "get_db", lambda: db)
    monkeypatch.setattr(l, "atomic", atomic)
    return db


def run(body, handler, action="test", key="request-key"):
    return l.execute(action, body, ACTOR, key, handler)


def opening(product="joori-bouquet", qty=100000, cost=1300):
    return run(d.Adjustment(warehouse_id="main", product_id=product, delta_milli=qty, unit_cost_fils=cost, reason="Fictional opening stock"), l.adjustment, "opening", "open-"+product)


def sale(**overrides):
    return d.Sale(**{**dict(channel_id="store", branch_id="store-demo", payment_method="cash",
                           items=[d.SaleItem(product_id="joori-bouquet", qty_milli=1000)]), **overrides})


def test_mvp_general_access_keeps_control_plane_separate():
    assert core.has_permission(ACTOR, "products.manage")
    assert core.can_use(ACTOR, "any", "any")
    assert core.admin_only(ACTOR) == ACTOR
    with pytest.raises(HTTPException):
        core.control_plane_admin(ACTOR)


def test_money_is_integer_fils_and_discount_allocation_is_conservative():
    assert d.kwd_to_fils("0.001") == 1
    assert d.kwd_to_fils("12.345") == 12345
    for amount in ("1.2345", "NaN", "Infinity", "-1"):
        with pytest.raises(ValueError): d.kwd_to_fils(amount)
    assert d.allocate(2, [1, 1, 1]) == [1, 1, 0]
    for amount in range(101):
        parts = d.allocate(amount, [7, 13, 3, 1])
        assert sum(parts) == amount
    with pytest.raises(ValidationError): d.SupplierPayment(supplier_id="s", amount_fils=1.2, payment_method="cash", date="2026-01-01")
    with pytest.raises(ValidationError): d.SaleItem(product_id="bad/path", qty_milli=1000)


@pytest.mark.parametrize("qty_milli", [1000, 2000, 10000, 1000000])
def test_sale_quantities_are_whole_units(qty_milli):
    assert d.SaleItem(product_id="p", qty_milli=qty_milli).qty_milli == qty_milli


@pytest.mark.parametrize("qty_milli", [0, 1, 500, 1500, -1000, 1001000, None, True, 1000.5])
def test_sale_quantities_reject_fractional_empty_and_invalid_values(qty_milli):
    with pytest.raises(ValidationError):
        d.SaleItem(product_id="p", qty_milli=qty_milli)


def test_api_rejects_fractional_sale_before_any_stock_or_invoice_write(db):
    opening()
    before = deepcopy(db.data)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        body = sale().model_dump(mode="json")
        body["items"][0]["qty_milli"] = 1500
        with TestClient(app) as client:
            response = client.post("/invoices", json=body, headers={"Idempotency-Key":"fractional-sale"})
            assert response.status_code == 422
        assert db.data == before
    finally:
        app.dependency_overrides.clear()


def test_returns_api_exposes_current_state_and_restores_only_good_stock(db):
    opening()
    created = run(sale(items=[d.SaleItem(product_id="joori-bouquet", qty_milli=2000)]), l.sale, "invoice.create")
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            body = dict(invoice_id=created["id"], product_id="joori-bouquet", branch_id="store-demo",
                        qty_milli=1000, condition="good", reason="Fictional return check")
            first = client.post("/returns", json=body, headers={"Idempotency-Key": "good-return-api"})
            assert first.status_code == 201 and first.json()["refund_fils"] == 5500
            assert client.post("/returns", json=body, headers={"Idempotency-Key": "good-return-api"}).json() == first.json()
            invoice = client.get(f'/invoices/{created["id"]}').json()
            assert invoice["state"]["returned"]["joori-bouquet"]["qty_milli"] == 1000
            balance = db.data["inventory_balances/"+l.key("main", "joori-bouquet")]
            assert balance["qty_milli"] == 99000
            body["condition"] = "damaged"
            second = client.post("/returns", json=body, headers={"Idempotency-Key": "damaged-return-api"})
            assert second.status_code == 201 and second.json()["refund_fils"] == 5500
            assert db.data["inventory_balances/"+l.key("main", "joori-bouquet")]["qty_milli"] == 99000
            invoice = client.get(f'/invoices/{created["id"]}').json()
            assert invoice["state"]["refund_fils"] == 11000
            assert invoice["state"]["returned"]["joori-bouquet"]["qty_milli"] == 2000
            before = deepcopy(db.data)
            assert client.post("/returns", json=body, headers={"Idempotency-Key": "excess-return-api"}).status_code == 409
            assert db.data == before
    finally:
        app.dependency_overrides.clear()


def test_return_invoice_picker_pages_newest_first_including_equal_timestamps(db):
    now = datetime.now(timezone.utc)
    for ident, at in [("old", now-timedelta(days=2)), ("new-a", now), ("new-b", now)]:
        db.collection("invoices").document(ident).set(dict(created_at=at, channel_id="store", branch_id="store-demo"))
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            params = dict(start=(now-timedelta(days=3)).date().isoformat(), end=(now+timedelta(days=1)).date().isoformat(),
                          newest_first="true", limit=1)
            ids = []
            for _ in range(3):
                response = client.get("/invoices", params=params)
                assert response.status_code == 200
                page = response.json()
                ids.extend(row["id"] for row in page["items"])
                params["after"] = page["next_cursor"]
            assert ids == ["new-b", "new-a", "old"]
            assert page["next_cursor"] is None
    finally:
        app.dependency_overrides.clear()


def test_sale_retry_binds_payload_and_does_not_repeat_number_or_stock(db):
    opening()
    request = sale(discount_type="percent", discount_bps=1000)
    first = run(request, l.sale, "invoice.create")
    state = deepcopy(db.data)
    assert run(request, l.sale, "invoice.create") == first
    assert db.data == state
    assert first["number"] == "POS-00001" and first["total_fils"] == 4950
    source = db.data[f"invoices/{first['id']}"]
    assert source["actor_uid"] == ACTOR["id"]
    assert source["lines"][0]["cost_fils"] == 1300
    assert source["lines"][0]["discount_fils"] == 550
    assert f"invoices/{first['id']}/lines/000" in db.data
    with pytest.raises(HTTPException) as error:
        run(sale(), l.sale, "invoice.create")
    assert error.value.status_code == 409


def test_failed_sale_has_no_counter_movement_or_partial_audit(db):
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error: run(sale(), l.sale)
    assert "Joori bouquet" in error.value.detail
    assert "Demo Central Warehouse" in error.value.detail
    assert "Available: 0; requested: 1" in error.value.detail
    assert db.data == before


def test_catalogue_numeric_unit_label_does_not_create_inventory(db):
    db.collection("products").document("joori-bouquet").update({"unit": "500"})
    with pytest.raises(HTTPException) as error:
        run(sale(), l.sale)
    assert "Available: 0" in error.value.detail
    assert not [name for name in db.data if name.startswith("inventory_balances/")]


def test_price_conflict_fails_atomically_and_customer_price_takes_precedence(db):
    opening()
    db.collection("price_lists").document(l.key("channel", "store", "joori-bouquet")).set({"price_fils": 5000, "active": True})
    db.collection("price_lists").document(l.key("customer", "green-leaf", "joori-bouquet")).set({"price_fils": 4500, "active": True})
    result = run(sale(customer_id="green-leaf", expected_total_fils=4500), l.sale)
    assert result["total_fils"] == 4500
    before = deepcopy(db.data)
    with pytest.raises(HTTPException):
        run(sale(items=[d.SaleItem(product_id="joori-bouquet", qty_milli=1000, expected_price_fils=5500)]), l.sale, key="stale-price")
    assert before == db.data


def test_company_sequence_is_shared_across_branches_and_reserved_after_cancel(db):
    opening()
    db.collection("branches").document("second").set({"channel_id": "trolley", "warehouse_id": "main", "active": True, "name_en": "Demo second"})
    first = run(sale(channel_id="trolley", branch_id="trolley-demo", customer_id="green-leaf"), l.sale, key="first-sale")
    original = deepcopy(db.data[f"invoices/{first['id']}"])
    run(d.Cancel(reason="Fictional cancellation"), l.cancellation(first["id"]), "cancel", "cancel-key")
    second = run(sale(channel_id="trolley", branch_id="second", customer_id="green-leaf"), l.sale, key="second-sale")
    assert (first["number"], second["number"]) == ("TGL#01", "TGL#02")
    assert db.data[f"invoices/{first['id']}"] == original
    assert db.data[f"invoice_state/{first['id']}"]["cancelled"] is True
    with pytest.raises(HTTPException): run(d.Cancel(reason="Again"), l.cancellation(first["id"]), key="another-cancel")


def test_concurrent_requests_have_one_sequence_and_duplicate_retries_share_result(db):
    opening()
    def create(n): return run(sale(channel_id="trolley", branch_id="trolley-demo", customer_id="green-leaf"), l.sale, "invoice.create", f"concurrent-{n}")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(create, list(range(25)) * 2))
    assert len({row["id"] for row in results}) == 25
    assert {row["number"] for row in results} == {f"TGL#{n:02d}" for n in range(1,26)}
    # This verifies application locking in the isolated adapter, not Firestore contention.


def test_purchase_produce_discounted_good_and_damaged_returns_reconcile(db):
    day = datetime.now(r.KUWAIT).date()
    run(d.Purchase(supplier_id="demo-grower", warehouse_id="main", supplier_reference="FIC-001", date=day,
                   items=[d.PurchaseItem(product_id="joori-stem", qty_milli=26000, unit_cost_fils=100)]), l.purchase, "purchase")
    run(d.Produce(warehouse_id="main", product_id="joori-bouquet", qty_milli=2000), l.production, "production")
    created = run(sale(discount_type="percent", discount_bps=1000), l.sale, "sale")
    for condition in ("good", "damaged"):
        result = run(d.Return(invoice_id=created["id"], product_id="joori-bouquet", branch_id="store-demo", qty_milli=500,
                              condition=condition, reason="Fictional returned half"), l.returned, "return", f"return-{condition}")
        assert result["refund_fils"] == 2475
    balance = db.data["inventory_balances/"+l.key("main", "joori-bouquet")]
    assert balance["qty_milli"] == 1500 and balance["value_fils"] == 1950
    result = r.report(day, day)
    assert result["gross_fils"] == 5500 and result["discounts_fils"] == 550
    assert result["returns_fils"] == 4950 and result["net_sales_fils"] == 0
    assert result["cogs_fils"] == 650 and result["net_profit_fils"] == -650
    assert result["by_group"]["wholesale"]["net_sales_fils"] == 0
    assert len([path for path in db.data if path.startswith("damaged_stock/")]) == 1
    before = deepcopy(db.data)
    with pytest.raises(HTTPException):
        run(d.Return(invoice_id=created["id"], product_id="joori-bouquet", branch_id="store-demo", qty_milli=1, condition="good", reason="Excess return"), l.returned, key="over-return")
    assert db.data == before


def test_production_insufficient_component_rolls_back_everything(db):
    opening("joori-stem", 12000, 100)
    before = deepcopy(db.data)
    with pytest.raises(HTTPException): run(d.Produce(warehouse_id="main", product_id="joori-bouquet", qty_milli=1000), l.production)
    assert db.data == before


def test_transfer_preserves_value_and_damage_is_separate_loss(db):
    opening(qty=3000)
    run(d.Transfer(from_warehouse_id="main", to_warehouse_id="shop", product_id="joori-bouquet", qty_milli=1000, reason="Demo transfer"), l.transfer)
    main = db.data["inventory_balances/"+l.key("main","joori-bouquet")]
    shop = db.data["inventory_balances/"+l.key("shop","joori-bouquet")]
    assert main["value_fils"] + shop["value_fils"] == 3900
    run(d.Adjustment(warehouse_id="shop", product_id="joori-bouquet", delta_milli=-1000, reason="Demo damage"), lambda w,b:l.adjustment(w,b,damaged=True), "damage")
    day = datetime.now(r.KUWAIT).date()
    assert r.report(day,day)["damage_loss_fils"] == 1300


def test_supplier_payment_does_not_allow_overpayment(db):
    db.collection("supplier_balances").document("demo-grower").set({"outstanding_fils": 1000})
    payment = d.SupplierPayment(supplier_id="demo-grower", amount_fils=600, payment_method="cheque", date="2026-11-15")
    run(payment, l.supplier_payment)
    assert db.data["supplier_balances/demo-grower"]["outstanding_fils"] == 400
    with pytest.raises(HTTPException): run(payment, l.supplier_payment, key="excess-payment")


def test_prefix_collision_and_edit_keep_old_prefix_reserved(db):
    with pytest.raises(HTTPException): catalog.save_entity("customers", "another", catalog.Customer(name_en="Fictional", prefix="tgl"), ACTOR)
    catalog.save_entity("customers", "green-leaf", catalog.Customer(name_en="Renamed fictional", prefix="NEW"), ACTOR)
    assert db.data["invoice_prefixes/TGL"]["customer_id"] == "green-leaf"
    assert db.data["invoice_prefixes/NEW"]["customer_id"] == "green-leaf"


def test_customer_without_prefix_gets_initials_and_first_invoice_number(db):
    result = catalog.save_entity("customers", "desert-petals", catalog.Customer(name_en="Desert Petal Company"), ACTOR)
    assert result == {"id": "desert-petals", "prefix": "DPC"}
    assert db.data["customers/desert-petals"]["prefix"] == "DPC"
    assert db.data["invoice_prefixes/DPC"]["customer_id"] == "desert-petals"
    opening()
    invoice = run(sale(channel_id="trolley", branch_id="trolley-demo", customer_id="desert-petals"), l.sale)
    assert invoice["number"] == "DPC#01"


@pytest.mark.parametrize("prefix", [None, "", "   "])
def test_empty_prefix_is_generated_on_create_and_kept_when_renaming(db, prefix):
    result = catalog.save_entity("customers", "desert", catalog.Customer(name_en="Desert Petals", prefix=prefix), ACTOR)
    assert result["prefix"] == "DP"
    renamed = catalog.save_entity("customers", "desert", catalog.Customer(name_en="A New Company Name", prefix=prefix), ACTOR)
    assert renamed["prefix"] == "DP"
    assert db.data["customers/desert"]["name_en"] == "A New Company Name"


def test_automatic_prefix_does_not_reuse_existing_or_retired_prefixes(db):
    first = catalog.save_entity("customers", "new-green-leaf", catalog.Customer(name_en="The Green Leaf"), ACTOR)
    assert first["prefix"] == "TGL2"
    catalog.save_entity("customers", "green-leaf", catalog.Customer(name_en="Renamed", prefix="OTHER"), ACTOR)
    second = catalog.save_entity("customers", "third-green-leaf", catalog.Customer(name_en="The Green Leaf"), ACTOR)
    assert second["prefix"] == "TGL3"
    assert db.data["invoice_prefixes/TGL"]["customer_id"] == "green-leaf"


def test_automatic_prefix_checks_legacy_customers_without_reservations(db):
    db.collection("customers").document("legacy").set({"name_en": "Legacy Company", "prefix": "DPC"})
    result = catalog.save_entity("customers", "new-company", catalog.Customer(name_en="Desert Petal Company"), ACTOR)
    assert result["prefix"] == "DPC2"


def test_automatic_prefix_never_claims_shared_pos_prefix(db):
    result = catalog.save_entity("customers", "pos-company", catalog.Customer(name_en="Point Of Sale"), ACTOR)
    assert result["prefix"] == "POS2"
    assert "invoice_prefixes/POS" not in db.data


@pytest.mark.parametrize("name,expected", [("Trolley", "TRO"), ("The Green Leaf", "TGL"),
                                          ("Café Rose", "CR"), ("شركة الزهور", "CUST"),
                                          ("123", "CUST")])
def test_company_name_prefix_examples(name, expected):
    from app.services.invoice_prefixes import company_initials
    assert company_initials(name) == expected


def test_concurrent_company_creation_reserves_distinct_automatic_prefixes(db):
    def create(number):
        return catalog.save_entity("customers", f"new-{number}", catalog.Customer(name_en="Desert Petals"), ACTOR)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(create, range(20)))
    assert {row["prefix"] for row in results} == {"DP", *[f"DP{n}" for n in range(2,21)]}
    assert all(db.data[f"invoice_prefixes/{row['prefix']}"]["customer_id"] == row["id"] for row in results)


def test_customer_rename_preserves_invoice_snapshot_and_next_number(db):
    catalog.save_entity("customers", "desert", catalog.Customer(name_en="Desert Petals"), ACTOR)
    opening()
    first = run(sale(channel_id="trolley", branch_id="trolley-demo", customer_id="desert"), l.sale, key="prefix-first")
    snapshot = deepcopy(db.data[f"invoices/{first['id']}"])
    catalog.save_entity("customers", "desert", catalog.Customer(name_en="A Different Name"), ACTOR)
    second = run(sale(channel_id="trolley", branch_id="trolley-demo", customer_id="desert"), l.sale, key="prefix-second")
    assert second["number"] == "DP#02"
    assert db.data[f"invoices/{first['id']}"] == snapshot


def test_customer_api_accepts_name_without_manual_prefix(db):
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            response = client.post("/customers", json={"name_en": "Desert Petal Company"})
            assert response.status_code == 201, response.text
            result = response.json()
            assert result["prefix"] == "DPC"
            updated = client.put(f"/customers/{result['id']}", json={"name_en": "Renamed Company"})
            assert updated.status_code == 200 and updated.json()["prefix"] == "DPC"
    finally:
        app.dependency_overrides.clear()


def test_kuwait_midnight_bounds_and_cancellation_period():
    from datetime import date
    start, end = r.bounds(date(2026,11,15),date(2026,11,15))
    assert start.isoformat() == "2026-11-14T21:00:00+00:00"
    assert end.isoformat() == "2026-11-15T21:00:00+00:00"
    result = r.summarize([], [{"subtotal_fils": 5000,"discount_fils":500,"total_fils":4500,"cost_fils":1000}], [], [], [])
    assert result["net_sales_fils"] == -4500 and result["cogs_fils"] == -1000


def test_excel_is_valid_ooxml_and_text_does_not_become_formula():
    result = workbook([("Report", [["=HYPERLINK(\"unsafe\")", "الزهور", 12345]])])
    with ZipFile(result) as archive:
        for name in archive.namelist(): ET.fromstring(archive.read(name))
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        assert '<f>' not in sheet and 'inlineStr' in sheet and '12345' in sheet


def test_api_validates_idempotency_and_supports_full_workflow(db):
    opening()
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            body = sale().model_dump(mode="json")
            assert client.post("/invoices", json=body).status_code == 422
            result = client.post("/invoices", json=body, headers={"Idempotency-Key":"api-sale-key"})
            assert result.status_code == 201, result.text
            invoice = result.json()
            assert client.post("/invoices", json=body, headers={"Idempotency-Key":"api-sale-key"}).json() == invoice
            assert client.get(f"/invoices/{invoice['id']}").json()["number"] == "POS-00001"
            day = datetime.now(r.KUWAIT).date().isoformat()
            report = client.get(f"/reports/financial?start={day}&end={day}")
            assert report.json()["net_sales_fils"] == 5500
            export = client.get(f"/exports/report.xlsx?start={day}&end={day}")
            assert export.status_code == 200 and ZipFile(BytesIO(export.content)).testzip() is None
    finally:
        app.dependency_overrides.clear()


def test_production_api_rejects_missing_identity_without_demo_override():
    with TestClient(app) as client:
        response = client.get("/warehouses")
        assert response.status_code == 401


def test_unlinked_return_is_explicit_and_reconciles_estimated_cost(db):
    body = d.UnlinkedReturn(channel_id="store", branch_id="store-demo", product_id="joori-bouquet", qty_milli=1000,
                            condition="good", reason="Original fictional invoice unavailable", refund_fils=5000, unit_cost_fils=1300)
    result = run(body, l.unlinked_return)
    assert result["unlinked"] is True
    source = db.data["returns/"+result["id"]]
    assert source["cost_is_manual_estimate"] is True
    day = datetime.now(r.KUWAIT).date()
    assert r.report(day,day)["unlinked_return_count"] == 1


def test_reconciliation_detects_tampered_projection_and_export_keeps_lines(db):
    from app.maintenance import reconcile, export
    from pathlib import Path
    import uuid
    opening()
    result = run(sale(), l.sale)
    assert reconcile(db)["ok"]
    destination = Path(__file__).resolve().parents[2] / ".qa" / ("test-export-"+uuid.uuid4().hex)
    manifest = export(db, destination, attachments=False)
    assert manifest["documents"] == len(db.data)
    assert f"invoices/{result['id']}/lines/000" in (destination / "documents.jsonl").read_text(encoding="utf-8")
    db.data["inventory_balances/"+l.key("main","joori-bouquet")]["qty_milli"] += 1
    assert not reconcile(db)["ok"]


def test_private_upload_promotes_validated_bytes_and_cannot_overwrite_final(db, monkeypatch):
    from app.integrations import storage
    monkeypatch.setattr(storage, "get_db", lambda: db)
    class R2:
        def __init__(self): self.objects = {}
        def generate_presigned_url(self, operation, **kwargs): return "https://example.invalid/object-specific"
        def head_object(self, Bucket, Key): return {"ContentLength":len(self.objects[Key]),"ContentType":"image/png"}
        def get_object(self, Bucket, Key): return {"Body":BytesIO(self.objects[Key])}
        def put_object(self, Bucket, Key, Body, **kwargs): self.objects[Key] = Body
    r2 = R2()
    monkeypatch.setattr(storage, "get_r2_client", lambda: r2)
    payload = b"\x89PNG\r\n\x1a\nfictional-data"
    upload = storage.create_upload("customer-name.png", "image/png",len(payload),"product_image",ACTOR)
    metadata = db.data["file_metadata/"+upload["file_id"]]
    assert "customer-name" not in metadata["staging_key"]
    with pytest.raises(HTTPException): storage.complete_upload(upload["file_id"],{"id":"other","role":"employee"})
    r2.objects[metadata["staging_key"]] = payload
    storage.complete_upload(upload["file_id"],ACTOR)
    metadata = db.data["file_metadata/"+upload["file_id"]]
    assert metadata["object_key"] != metadata["staging_key"]
    r2.objects[metadata["staging_key"]] = b"changed-after-completion"
    storage.complete_upload(upload["file_id"],ACTOR)
    assert r2.objects[metadata["object_key"]] == payload
    with pytest.raises(HTTPException): storage.create_upload("bad.html","image/png",10,"product_image",ACTOR)
    assert not storage.valid_bytes(b"<script>bad</script>","image/png")
