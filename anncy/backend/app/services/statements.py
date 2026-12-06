"""Customer statement from current invoices and account events, in integer fils and Kuwait dates."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi import HTTPException

from ..core import get_db, can_use
from .. import pos_catalogue
from .ledger import invoice_payment_view
from .reporting import KUWAIT, bounds

SOURCE_LIMIT = 10000


def _read(query, validate=True):
    snapshots = list(query.limit(SOURCE_LIMIT + 1).stream())
    if len(snapshots) > SOURCE_LIMIT:
        raise HTTPException(422, "Statement exceeds 10000 source records; use a complete account export")
    rows = [{"id": row.id, **row.to_dict()} for row in snapshots]
    if validate and any(row.get("schema_version") != 2 for row in rows):
        raise HTTPException(409, "Legacy account records require migration before statements can be generated")
    return rows


def _timestamp(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
        except ValueError:
            pass
    raise HTTPException(409, "A source record has no valid accounting timestamp; review it before generating a statement")


def _amount(row, field):
    amount = row.get(field)
    if type(amount) is not int or amount < 0:
        raise HTTPException(409, "A source record has an invalid integer-fils amount; review it before generating a statement")
    return amount


def _customer_data(db, customer_id):
    refs = [db.collection(collection).document(customer_id)
            for collection in ("customers", pos_catalogue.CATALOGUE_COLLECTION)]
    snapshots = {snapshot.reference.path: snapshot.to_dict() for snapshot in db.get_all(refs)}
    customer = snapshots.get(refs[0].path)
    configured = pos_catalogue.customer_from_catalogue(customer_id, snapshots.get(refs[1].path))
    if customer is None and not configured:
        raise HTTPException(404, "Customer/company not found")
    existing = customer or {}
    data = {**existing, **({k: v for k, v in configured.items() if k != "products"} if configured else {})}
    if existing.get("prefix"):
        data["prefix"] = existing["prefix"]
    return {**data, "_simple_company": configured is not None}


def _account_events(customer_id: str, end: date):
    _, upper = bounds(end, end)
    db = get_db()
    customer_data = _customer_data(db, customer_id)
    invoices = _read(db.collection("invoices").where("customer_id", "==", customer_id))
    invoices = [row for row in invoices if _timestamp(row.get("created_at")) < upper]
    invoice_map = {row["id"]: row for row in invoices}
    receipt_proofs = {row["invoice_id"]: row for row in _read(
        db.collection("invoice_receipts").where("customer_id", "==", customer_id), validate=False)}
    deleted_invoices = {row["invoice_id"] for row in _read(
        db.collection("invoice_deletions").where("customer_id", "==", customer_id))}
    # New return business dates may be earlier than their recording timestamp.
    # The bounded source read also retains older returns without customer IDs.
    returns = _read(db.collection("returns"), validate=False)
    cancellations = _read(db.collection("cancellations").where("created_at", "<", upper), validate=False)
    payments = _read(db.collection("customer_payments").where("customer_id", "==", customer_id))
    corrections = _read(db.collection("invoice_payment_corrections").where("customer_id", "==", customer_id))
    corrections = [row for row in corrections if _timestamp(row.get("created_at")) < upper]
    correction_map = {row["invoice_id"]: row for row in corrections}
    events = []

    def add(source, kind, debit=0, credit=0, invoice=None, payment_number="", return_number="", order=0, **metadata):
        invoice = invoice or {}
        stamp = _timestamp(source.get("created_at"))
        business_date = source.get("date") if kind in {"receipt", "refund", "return", "return_refund"} else None
        event_date = date.fromisoformat(business_date) if business_date else stamp.astimezone(KUWAIT).date()
        if event_date > end:
            return
        row = {
            "id": f'{kind}:{source["id"]}', "kind": kind, "date": event_date.isoformat(),
            "location": invoice.get("branch_name_en") or source.get("branch_name_en", ""),
            "po_number": invoice.get("po_number") or "",
            "invoice_number": invoice.get("number", ""), "invoice_id": invoice.get("id"),
            "return_number": return_number, "payment_number": payment_number,
            "debit_fils": debit, "credit_fils": credit,
            "description": source.get("reason", ""), "payment_method": source.get("payment_method", invoice.get("payment_method", "")),
            "_sort": (event_date.isoformat(), stamp, source["id"], order),
            **metadata,
        }
        if invoice.get("id") in deleted_invoices:
            row.update(invoice_deleted=True, receipt_proof=None)
        events.append(row)

    for invoice in invoices:
        amount = _amount(invoice, "total_fils")
        add(invoice, "invoice", debit=amount, invoice=invoice, receipt_proof=receipt_proofs.get(invoice["id"]))
        if invoice.get("payment_method") != "on_account":
            correction = correction_map.get(invoice["id"])
            add(invoice, "settlement", credit=amount, invoice=invoice,
                payment_number=f'POS / {invoice["number"]}', order=1,
                payment_reversed=bool(correction), payment_correction_id=correction["id"] if correction else None,
                reversal_reference=correction.get("reference", "") if correction else "")
    for source in corrections:
        invoice = invoice_map.get(source.get("invoice_id"))
        if not invoice:
            continue
        add(source, "payment_correction", debit=_amount(source, "total_fils"), invoice=invoice,
            payment_number=source["reference"], original_payment_method=source["original_payment_method"],
            payment_reversal=True, payment_correction_id=source["id"])
    for source in returns:
        invoice = invoice_map.get(source.get("invoice_id"))
        standalone = (source.get("standalone_company_return") is True and source.get("customer_id") == customer_id
                      and source.get("settlement") == "account_credit")
        if not invoice and not standalone:
            continue
        if source.get("schema_version") != 2:
            raise HTTPException(409, "Legacy account returns require migration before statements can be generated")
        amount = _amount(source, "refund_fils")
        reference = (source.get("invoice_reference") or "").strip() or (invoice or source).get("number", "")
        add(source, "return", credit=amount, invoice=invoice, return_number=reference)
        if invoice and invoice.get("payment_method") != "on_account" and source.get("settlement") != "account_credit":
            add(source, "return_refund", debit=amount, invoice=invoice,
                return_number=reference, payment_number=f'REFUND / {reference}', order=1)
    for source in cancellations:
        invoice = invoice_map.get(source.get("invoice_id"))
        if not invoice:
            continue
        if source.get("schema_version") != 2:
            raise HTTPException(409, "Legacy account cancellations require migration before statements can be generated")
        amount = _amount(source, "total_fils")
        add(source, "cancellation", credit=amount, invoice=invoice, return_number=f'CANCEL / {invoice["number"]}')
        if source.get("payment_method", invoice.get("payment_method")) != "on_account":
            add(source, "cancellation_refund", debit=amount, invoice=invoice,
                payment_number=f'REFUND / {invoice["number"]}', order=1)
    for source in payments:
        amount = _amount(source, "amount_fils")
        kind = source.get("kind", "receipt")
        if kind not in {"receipt", "refund"}:
            raise HTTPException(409, "Customer payment has an unknown entry type")
        add(source, kind, debit=amount if kind == "refund" else 0,
            credit=amount if kind == "receipt" else 0, payment_number=source["reference"], receipt_file_id=source.get("receipt_file_id"))
    events.sort(key=lambda row: row["_sort"])
    return customer_data, events


def statement(customer_id: str, start: date, end: date):
    bounds(start, end)
    customer_data, events = _account_events(customer_id, end)
    opening = sum(row["debit_fils"] - row["credit_fils"] for row in events if row["date"] < start.isoformat())
    balance = opening
    rows = []
    for row in events:
        if row["date"] < start.isoformat():
            continue
        balance += row["debit_fils"] - row["credit_fils"]
        row.pop("_sort")
        rows.append({**row, "balance_fils": balance})
    return {
        "customer": {"id": customer_id, **{key: customer_data.get(key, "") for key in ("name_en", "name_ar", "prefix")}},
        "start": start.isoformat(), "end": end.isoformat(), "currency": "KWD", "simple_company": customer_data["_simple_company"],
        "opening_balance_fils": opening, "total_debit_fils": sum(row["debit_fils"] for row in rows),
        "total_credit_fils": sum(row["credit_fils"] for row in rows), "closing_balance_fils": balance,
        "rows": rows,
        "notices": [
            "Paid-at-checkout invoices include a separate settlement. Current goods returns credit the company account; refunds are recorded separately.",
            "On-account invoices remain due until a customer receipt or credit note is recorded. A negative balance is customer credit.",
            "Opening balance includes recorded account activity before the selected period. Unlinked returns have no customer attribution and are excluded.",
        ],
    }


def company_accounts(as_of: date):
    companies = []
    for configured in pos_catalogue.all_customers(db=get_db()):
        ident = configured["id"]
        customer, events = _account_events(ident, as_of)
        total = lambda kinds, field: sum(row[field] for row in events if row["kind"] in kinds)
        balance = sum(row["debit_fils"] - row["credit_fils"] for row in events)
        companies.append({
            "customer": {"id": ident, **{k: customer.get(k, "") for k in ("name_en", "name_ar", "prefix")}},
            "invoiced_fils": total({"invoice"}, "debit_fils") - total({"cancellation"}, "credit_fils"),
            "received_fils": total({"settlement", "receipt"}, "credit_fils") - total({"payment_correction"}, "debit_fils"),
            "returned_fils": total({"return"}, "credit_fils"),
            "refunded_fils": total({"refund", "return_refund", "cancellation_refund"}, "debit_fils"),
            "balance_fils": balance, "outstanding_fils": max(0, balance), "credit_fils": max(0, -balance),
        })
    return {"as_of": as_of.isoformat(), "currency": "KWD", "companies": companies,
            "total_outstanding_fils": sum(row["outstanding_fils"] for row in companies),
            "total_credit_fils": sum(row["credit_fils"] for row in companies),
            "net_balance_fils": sum(row["balance_fils"] for row in companies)}


def _page(records, cursor, limit, sort_key):
    records.sort(key=sort_key, reverse=True)
    if cursor:
        records = [row for row in records if sort_key(row) < sort_key(cursor)]
    items = records[:limit]
    return {"items": items, "next_cursor": items[-1]["id"] if len(records) > limit else None}


def company_invoices(customer_id: str, start: date, end: date, limit=100, after=None):
    lower, upper = bounds(start, end)
    db = get_db()
    _customer_data(db, customer_id)
    sources = _read(db.collection("invoices").where("customer_id", "==", customer_id))
    records = []
    for row in sources:
        if not lower <= _timestamp(row.get("created_at")) < upper:
            continue
        state = db.collection("invoice_state").document(row["id"]).get().to_dict() or {}
        if row.get("status") == "cancelled" or state.get("cancelled"):
            continue
        records.append({**row, **invoice_payment_view(row, state), "state": state})
    cursor = _cursor(db, "invoices", after, customer_id) if after else None
    return _page(records, cursor, limit, lambda row: (_timestamp(row.get("created_at")), row["id"]))


def _cursor(db, collection, ident, customer_id):
    snapshot = db.collection(collection).document(ident).get()
    if not snapshot.exists or snapshot.to_dict().get("customer_id") != customer_id:
        raise HTTPException(422, "Invalid company record cursor")
    return {"id": snapshot.id, **snapshot.to_dict()}


def _company_return_rows(db, customer_id, start, end):
    bounds(start, end)
    _customer_data(db, customer_id)
    sources = _read(db.collection("returns").where("customer_id", "==", customer_id))
    def business_date(row):
        return row.get("date") or _timestamp(row.get("created_at")).astimezone(KUWAIT).date().isoformat()
    return [{**row, "date": business_date(row),
             "number": row.get("number") or f'RET-{row["id"][:12].upper()}'}
            for row in sources if start.isoformat() <= business_date(row) <= end.isoformat()]


def company_returns(customer_id: str, start: date, end: date, limit=100, after=None):
    db = get_db()
    records = _company_return_rows(db, customer_id, start, end)
    cursor = _cursor(db, "returns", after, customer_id) if after else None
    return _page(records, cursor, limit, lambda row: (row["date"], _timestamp(row.get("created_at")), row["id"]))


def company_return_journal(customer_id, start, end, actor, limit=100, after=None):
    db = get_db()
    records = {}
    for row in _company_return_rows(db, customer_id, start, end):
        if not can_use(actor, row.get("channel_id") or pos_catalogue.CHANNEL_ID, row.get("branch_id")):
            continue
        return_id = row.get("return_group_id") or row["id"]
        group = records.setdefault(return_id, {"id": return_id, "number": row["number"], "date": row["date"],
            "created_at": row["created_at"], "revision": row.get("revision", 0),
            "branch_id": row.get("branch_id"), "branch_name_en": row.get("branch_name_en", ""),
            "branch_name_ar": row.get("branch_name_ar", ""), "reason": row.get("reason", ""),
            "invoice_reference": row.get("invoice_reference"), "refund_fils": 0, "items": []})
        group["refund_fils"] += _amount(row, "refund_fils")
        group["items"].append({key: row.get(key) for key in ("id", "product_id", "name_en", "name_ar", "qty_milli",
                                                           "condition", "unit_price_fils", "refund_fils")})
    cursor = records.get(after) if after else None
    if after and not cursor:
        raise HTTPException(422, "Invalid cursor for the selected return dates")
    page = _page(list(records.values()), cursor, limit,
                 lambda row: (row["date"], _timestamp(row["created_at"]), row["id"]))
    if not page["items"]:
        return page
    refs = [db.collection("company_returns").document(row["id"]) for row in page["items"]]
    fields = ("customer_id", "channel_id", "branch_id", "standalone_company_return", "revision", "receipt_file_id", "receipt_filename")
    headers = {snapshot.id: snapshot.to_dict() for snapshot in db.get_all(refs, field_paths=fields) if snapshot.exists}
    for row in page["items"]:
        row["items"].sort(key=lambda line: line["id"])
        header = headers.get(row["id"], {})
        if (header.get("customer_id") == customer_id
                and can_use(actor, header.get("channel_id") or pos_catalogue.CHANNEL_ID, header.get("branch_id"))):
            row["editable"] = header.get("standalone_company_return") is True and header.get("revision", 0) == row["revision"]
            if header.get("receipt_file_id"):
                row["receipt_filename"] = header.get("receipt_filename")
    return page


def company_return_receipt(return_id, actor):
    from ..integrations.storage import create_download

    record = get_db().collection("company_returns").document(return_id).get().to_dict() or {}
    file_id = record.get("receipt_file_id")
    if not file_id:
        raise HTTPException(404, "Return receipt not found")
    if not can_use(actor, record.get("channel_id") or pos_catalogue.CHANNEL_ID, record.get("branch_id")):
        raise HTTPException(403, "No access to this return receipt")
    return create_download(file_id, actor, return_receipt_group_id=return_id)


def company_returnable_products(customer_id, on_date, actor=None):
    from .return_allocation import availability
    return availability(get_db(), customer_id, on_date, actor=actor)


def statement_workbook(data):
    """Printable current eight-column or legacy nine-column company statement."""
    out = BytesIO()
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rows = []
    current = data.get("simple_company", any(row["id"] == data["customer"]["id"] for row in pos_catalogue.CUSTOMERS))
    debit_col, credit_col, balance_col = ("F", "G", "H") if current else ("G", "H", "I")
    text_end = chr(ord(debit_col) - 1)
    before_balance = chr(ord(balance_col) - 1)
    text_keys = ["date", "po_number", "invoice_number", "return_number", "payment_number"]
    if not current:
        text_keys.insert(1, "location")

    def text_cell(ref, value, style=0):
        safe = "".join(char for char in str(value) if char in "\t\n\r" or ord(char) >= 32)
        return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(safe)}</t></is></c>'

    def number_cell(ref, fils, style=3, formula=None):
        value = f"{Decimal(fils) / 1000:.3f}"
        return f'<c r="{ref}" s="{style}">' + (f'<f>{formula}</f>' if formula else "") + f'<v>{value}</v></c>'

    def row(number, cells, height=24):
        rows.append(f'<row r="{number}" ht="{height}" customHeight="1">{"".join(cells)}</row>')

    row(1, [text_cell("A1", "ANNCY FLOWERS", 1)], 32)
    row(2, [text_cell("A2", "STATEMENT OF ACCOUNT / كشف حساب", 2)], 27)
    row(3, [text_cell("A3", "Company / الشركة", 5), text_cell("C3", data["customer"]["name_en"], 6)])
    row(4, [text_cell("A4", "Period / الفترة", 5), text_cell("C4", f'{data["start"]} — {data["end"]}', 6),
            text_cell(f"{debit_col}4", "Account / الحساب", 5), text_cell(f"{balance_col}4", data["customer"].get("prefix") or data["customer"]["id"], 6)])
    row(5, [text_cell("A5", "Pay to / يدفع إلى", 5), text_cell("C5", "ANNCY FLOWERS", 6), text_cell(f"{debit_col}5", "Currency / العملة", 5), text_cell(f"{balance_col}5", "KWD", 6)])
    english = ["Date", "Location", "P.O. Number", "Invoice Number", "Goods Return Number", "Payment Number", "Debit", "Credit", "Balance"]
    arabic = ["التاريخ", "الفرع", "رقم الشراء", "رقم الفاتورة", "رقم المرتجع", "رقم الدفعة", "مدين", "دائن", "الرصيد"]
    if current:
        english.pop(1)
        arabic.pop(1)
    row(7, [text_cell(f'{chr(65+n)}7', label, 2) for n, label in enumerate(english)], 30)
    row(8, [text_cell(f'{chr(65+n)}8', label, 2) for n, label in enumerate(arabic)], 26)
    row(9, [text_cell("B9", "OPENING BALANCE / الرصيد الافتتاحي", 5), number_cell(f"{balance_col}9", data["opening_balance_fils"], 7)], 26)
    for n, item in enumerate(data["rows"], 10):
        style = 9 if n % 2 else 0
        money_style = 10 if n % 2 else 3
        values = [item[key] or "" for key in text_keys]
        cells = [text_cell(f'{chr(65+c)}{n}', value, style) for c, value in enumerate(values)]
        cells += [number_cell(f'{debit_col}{n}', item["debit_fils"], money_style), number_cell(f'{credit_col}{n}', item["credit_fils"], money_style),
                  number_cell(f'{balance_col}{n}', item["balance_fils"], money_style, f'{balance_col}{n-1}+{debit_col}{n}-{credit_col}{n}')]
        row(n, cells, 23)
    total = len(data["rows"]) + 10
    row(total, [text_cell(f'A{total}', "PERIOD TOTALS / إجمالي الفترة", 5),
                number_cell(f'{debit_col}{total}', data["total_debit_fils"], 7), number_cell(f'{credit_col}{total}', data["total_credit_fils"], 7),
                number_cell(f'{balance_col}{total}', data["closing_balance_fils"], 7)], 29)
    row(total + 1, [text_cell(f'A{total+1}', "CLOSING BALANCE / الرصيد الختامي", 2), number_cell(f'{balance_col}{total+1}', data["closing_balance_fils"], 8)], 29)
    row(total + 3, [text_cell(f'A{total+3}', "Positive balance: amount due to ANNCY FLOWERS. Negative balance: customer credit.", 4)], 32)
    row(total + 4, [text_cell(f'A{total+4}', "Payments at checkout appear separately. Company returns credit the account; refund payouts are separate entries.", 4)], 32)
    merges = [f"A1:{balance_col}1", f"A2:{balance_col}2", "A3:B3", f"C3:{balance_col}3",
              "A4:B4", f"C4:{text_end}4", f"{debit_col}4:{credit_col}4",
              "A5:B5", f"C5:{text_end}5", f"{debit_col}5:{credit_col}5", f"B9:{before_balance}9",
              f"A{total}:{text_end}{total}", f"A{total+1}:{before_balance}{total+1}",
              f"A{total+3}:{balance_col}{total+3}", f"A{total+4}:{balance_col}{total+4}"]
    widths = [14, 27, 20, 23, 26, 29, 18, 18, 20]
    if current:
        widths.pop(1)
    sheet = f'''<worksheet xmlns="{ns}"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><dimension ref="A1:{balance_col}{total+4}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="8" topLeftCell="A9" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="23"/><cols>{''.join(f'<col min="{n}" max="{n}" width="{width}" customWidth="1"/>' for n,width in enumerate(widths,1))}</cols><sheetData>{''.join(rows)}</sheetData><mergeCells count="{len(merges)}">{''.join(f'<mergeCell ref="{ref}"/>' for ref in merges)}</mergeCells><printOptions horizontalCentered="1"/><pageMargins left="0.25" right="0.25" top="0.4" bottom="0.4" header="0.2" footer="0.2"/><pageSetup paperSize="9" orientation="landscape" fitToWidth="1" fitToHeight="0"/><headerFooter><oddFooter>&amp;L ANNCY FLOWERS &amp;R Page &amp;P of &amp;N</oddFooter></headerFooter></worksheet>'''
    styles = f'''<styleSheet xmlns="{ns}"><numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.000;[Red]-#,##0.000"/></numFmts><fonts count="4"><font><sz val="10"/><color rgb="FF233247"/><name val="Calibri"/></font><font><b/><sz val="22"/><color rgb="FF173B69"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font><font><b/><sz val="10"/><color rgb="FF233247"/><name val="Calibri"/></font></fonts><fills count="5"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF173B69"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFE9EFF7"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFF4F7FB"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="2"><border/><border><bottom style="hair"><color rgb="FFD9E1EC"/></bottom></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="11"><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0"><alignment vertical="center" horizontal="center" wrapText="1"/></xf><xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1"><alignment horizontal="right" vertical="center"/></xf><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"><alignment wrapText="1" vertical="center"/></xf><xf numFmtId="0" fontId="3" fillId="3" borderId="1" xfId="0"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="164" fontId="3" fillId="3" borderId="1" xfId="0" applyNumberFormat="1"><alignment horizontal="right" vertical="center"/></xf><xf numFmtId="164" fontId="2" fillId="2" borderId="1" xfId="0" applyNumberFormat="1"><alignment horizontal="right" vertical="center"/></xf><xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="164" fontId="0" fillId="4" borderId="1" xfId="0" applyNumberFormat="1"><alignment horizontal="right" vertical="center"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    if current:
        styles = styles.replace("FF173B69", "FF173D32").replace("FFE9EFF7", "FFEDF5F0").replace("FFF4F7FB", "FFF7FAF8")
    with ZipFile(out, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Statement of account" sheetId="1" r:id="rId1"/></sheets><definedNames><definedName name="_xlnm.Print_Titles" localSheetId="0">\'Statement of account\'!$7:$8</definedName><definedName name="_xlnm.Print_Area" localSheetId="0">\'Statement of account\'!$A$1:${balance_col}${total+4}</definedName></definedNames><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        archive.writestr("xl/styles.xml", styles)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    out.seek(0)
    return out
