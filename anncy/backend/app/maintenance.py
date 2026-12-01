"""Trusted, read-only reconciliation and complete typed JSONL/attachment export.

Run from backend: python -m app.maintenance reconcile
or: python -m app.maintenance export --output <new-empty-directory>
Does not schedule backups, restore over production, or repair source records.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from .core import get_db, get_r2_client
from .services.ledger import key


def encode(value):
    if isinstance(value, datetime): return {"__type__": "timestamp", "value": value.isoformat()}
    if isinstance(value, bytes):
        import base64
        return {"__type__": "bytes", "value": base64.b64encode(value).decode()}
    if hasattr(value, "latitude") and hasattr(value, "longitude"):
        return {"__type__": "geopoint", "latitude": value.latitude, "longitude": value.longitude}
    if hasattr(value, "path"): return {"__type__": "reference", "value": value.path}
    raise TypeError(f"Unsupported Firestore value type: {type(value).__name__}")


def documents(collection):
    cursor = None
    while True:
        query = collection.order_by("__name__").limit(500)
        if cursor: query = query.start_after(cursor)
        rows = list(query.stream())
        for row in rows:
            yield row
            for subcollection in row.reference.collections():
                yield from documents(subcollection)
        if len(rows) < 500: break
        cursor = rows[-1]


def reconcile(db):
    expected = defaultdict(lambda: {"qty_milli": 0, "value_fils": 0})
    for row in db.collection("inventory_moves").stream():
        data = row.to_dict()
        ident = key(data["warehouse_id"], data["product_id"])
        expected[ident]["qty_milli"] += data["delta_milli"]
        expected[ident]["value_fils"] += data["value_delta_fils"]
    actual = {row.id: row.to_dict() for row in db.collection("inventory_balances").stream()}
    errors = []
    for ident in set(expected) | set(actual):
        if any(expected[ident][field] != actual.get(ident, {}).get(field, 0) for field in ("qty_milli", "value_fils")):
            errors.append({"kind": "stock", "id": ident, "expected": expected[ident], "actual": actual.get(ident)})
    supplier = defaultdict(int)
    for row in db.collection("purchases").stream():
        data = row.to_dict(); supplier[data["supplier_id"]] += data["amount_fils"]
    for row in db.collection("supplier_payments").stream():
        data = row.to_dict(); supplier[data["supplier_id"]] -= data["amount_fils"]
    actual_suppliers = {row.id: row.to_dict().get("outstanding_fils", 0) for row in db.collection("supplier_balances").stream()}
    for ident in set(supplier) | set(actual_suppliers):
        if supplier[ident] != actual_suppliers.get(ident, 0):
            errors.append({"kind": "supplier", "id": ident, "expected": supplier[ident], "actual": actual_suppliers.get(ident, 0)})
    for row in db.collection("invoices").stream():
        data = row.to_dict()
        if data.get("schema_version") != 2:
            errors.append({"kind": "legacy_invoice", "id": row.id}); continue
        if sum(line["total_fils"] for line in data["lines"]) != data["total_fils"] or data["subtotal_fils"] - data["discount_fils"] != data["total_fils"]:
            errors.append({"kind": "invoice_total", "id": row.id})
        if sum(line["discount_fils"] for line in data["lines"]) != data["discount_fils"]:
            errors.append({"kind": "discount", "id": row.id})
        state = db.collection("invoice_state").document(row.id).get().to_dict() or {}
        refund = sum(record.to_dict().get("refund_fils", 0) for record in db.collection("returns").where("invoice_id", "==", row.id).stream())
        if refund > data["total_fils"] or refund != state.get("refund_fils", 0):
            errors.append({"kind": "refund", "id": row.id})
    return {"ok": not errors, "exceptions": errors, "checked_at": datetime.now(timezone.utc).isoformat()}


def export(db, output: Path, attachments=True):
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new empty export directory")
    output.mkdir(parents=True, exist_ok=True)
    files, count = [], 0
    with (output / "documents.jsonl").open("w", encoding="utf-8") as handle:
        for collection in db.collections():
            for row in documents(collection):
                handle.write(json.dumps({"path": row.reference.path, "data": row.to_dict()}, default=encode, ensure_ascii=False)+"\n")
                count += 1
    if attachments:
        for row in db.collection("file_metadata").stream():
            data = row.to_dict()
            if data.get("status") != "ready": continue
            # Local filename derives from opaque document ID, not an untrusted object key.
            relative = f"attachments/{hashlib.sha256(row.id.encode()).hexdigest()}.bin"
            target = output / relative
            target.parent.mkdir(exist_ok=True)
            get_r2_client().download_file(data["bucket"], data["object_key"], str(target))
            with target.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            if data.get("sha256") and digest != data["sha256"]:
                raise ValueError(f"Attachment checksum mismatch for {row.id}")
            files.append({"file_id": row.id, "object_key": data["object_key"], "local_path": relative, "sha256": digest})
    with (output / "documents.jsonl").open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    manifest = {"export_version": 1, "created_at": datetime.now(timezone.utc).isoformat(), "documents": count,
                "documents_sha256": digest, "attachments_included": attachments, "files": files,
                "consistency": "Not a point-in-time snapshot; quiesce writes or pair with a managed Firestore export"}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["reconcile", "export"])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--without-attachments", action="store_true")
    args = parser.parse_args()
    if args.action == "reconcile":
        result = reconcile(get_db()); print(json.dumps(result, indent=2)); raise SystemExit(0 if result["ok"] else 2)
    if not args.output: parser.error("export requires --output")
    result = export(get_db(), args.output, not args.without_attachments)
    print(f"Exported {result['documents']} documents and {len(result['files'])} files; verify manifest.json and encrypt this directory.")


if __name__ == "__main__": main()
