"""Private photos of customer-stamped invoices; financial sources stay immutable."""
from fastapi import HTTPException

from .. import core, domain as d
from ..integrations.storage import create_download


def attach(invoice_id):
    def save(work, body: d.InvoiceReceiptProof):
        invoice = work.read("invoices", invoice_id)
        if not core.can_use(work.actor, invoice["channel_id"], invoice.get("branch_id")):
            raise HTTPException(403, "No access to this invoice")
        state = work.read("invoice_state", invoice_id, required=False) or {}
        if state.get("deleted"):
            raise HTTPException(404, "Invoice has been deleted")
        current = work.read("invoice_receipts", invoice_id, required=False)
        if (current or {}).get("file_id") != body.expected_file_id:
            raise HTTPException(409, "Receipt proof changed. Reload the invoice before replacing its photo.")
        file = work.read("file_metadata", body.file_id)
        if (file.get("status") != "ready" or file.get("purpose") != "invoice_receipt_proof"
                or file.get("uploaded_by") != work.actor["id"]
                or file.get("content_type") not in {"image/jpeg", "image/png", "image/webp"}):
            raise HTTPException(422, "Use your completed upload of a stamped invoice photo")
        if file.get("invoice_id") not in (None, invoice_id):
            raise HTTPException(409, "This photo is already linked to another invoice")
        proof = {"invoice_id": invoice_id, "customer_id": invoice.get("customer_id"),
                 "file_id": body.file_id, "filename": file["original_filename"],
                 "created_at": work.now, "actor_uid": work.actor["id"], "schema_version": 2}
        work.source("invoice_receipt_history", {**proof, "previous_file_id": (current or {}).get("file_id")})
        work.put("invoice_receipts", invoice_id, proof)
        work.put("file_metadata", body.file_id, {**file, "invoice_id": invoice_id})
        return {"id": invoice_id, **proof}
    return save


def download(invoice_id, actor):
    db = core.get_db()
    invoice = db.collection("invoices").document(invoice_id).get()
    if not invoice.exists:
        raise HTTPException(404, "Invoice not found")
    data = invoice.to_dict()
    if not core.can_use(actor, data["channel_id"], data.get("branch_id")):
        raise HTTPException(403, "No access to this invoice")
    state = db.collection("invoice_state").document(invoice_id).get().to_dict() or {}
    if state.get("deleted"):
        raise HTTPException(404, "Invoice has been deleted")
    proof = db.collection("invoice_receipts").document(invoice_id).get()
    if not proof.exists:
        raise HTTPException(404, "No receipt proof is attached to this invoice")
    return create_download(proof.to_dict()["file_id"], actor, allow_linked_invoice_proof=True)
