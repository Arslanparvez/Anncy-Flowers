from __future__ import annotations

from datetime import date, datetime, timezone

from app.routers import branch_reports


class Snapshot:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return self._data


class Document:
    def __init__(self, data):
        self.data = data

    def get(self):
        return Snapshot(self.data)


class Collection:
    def __init__(self, data):
        self.data = data

    def document(self, key):
        return Document(self.data.get(key))


def test_branch_report_summarizes_sales_returns_and_removes_costs(monkeypatch):
    collections = {
        "branches": {"branch-1": {"channel_id": "channel-1", "name_en": "Store", "active": True}},
        "channels": {"channel-1": {"name_en": "Physical Store"}},
    }
    monkeypatch.setattr(branch_reports, "C", lambda name: Collection(collections[name]))
    monkeypatch.setattr(branch_reports, "_reporting_invoices", lambda user, start, end: [
        {"id": "inv-1", "channel_id": "channel-1", "branch_id": "branch-1", "status": "active",
         "number": "POS-00001", "total": 18, "subtotal": 20, "discount": 2,
         "created_at": datetime(2026, 7, 7, 12, tzinfo=timezone.utc),
         "lines": [{"product_id": "p1", "name_en": "Roses", "cost": 5, "total": 18}]},
        {"id": "inv-2", "channel_id": "channel-1", "branch_id": "branch-2", "status": "active",
         "total": 99, "subtotal": 99, "discount": 0},
        {"id": "inv-3", "channel_id": "channel-1", "branch_id": "branch-1", "status": "cancelled",
         "number": "POS-00002", "total": 10, "subtotal": 10, "discount": 0},
    ])
    monkeypatch.setattr(branch_reports, "_reporting_returns", lambda user, start, end: [
        {"id": "ret-1", "channel_id": "channel-1", "branch_id": "branch-1", "condition": "good",
         "value": 3, "at": datetime(2026, 7, 7, 13, tzinfo=timezone.utc), "invoice_number": "POS-00001"},
        {"id": "ret-2", "channel_id": "channel-1", "branch_id": "branch-1", "condition": "damaged",
         "value": 2, "at": datetime(2026, 7, 7, 14, tzinfo=timezone.utc)},
    ])

    result = branch_reports.branch_report(
        "branch-1", period="day", day=date(2026, 7, 7),
        user={"role": "employee", "channel_ids": ["channel-1"], "branch_ids": ["branch-1"], "permissions": ["sales.read"]},
    )

    assert result["sales"] == 18
    assert result["invoices"] == 1
    assert result["discounts"] == 2
    assert result["returns"] == 3
    assert result["damaged"] == 2
    assert result["net"] == 15
    transaction_dates = [record["at"] or "" for record in result["transactions"]]
    assert transaction_dates == sorted(transaction_dates)
    assert {record["id"] for record in result["transactions"]} == {"inv-1", "inv-3", "ret-1", "ret-2"}
    sale = next(record for record in result["transactions"] if record["id"] == "inv-1")
    assert "cost" not in sale["lines"][0]
