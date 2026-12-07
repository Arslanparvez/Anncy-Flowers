"""Isolated in-memory adapter for the explicit local demonstration and unit tests.

Never selected by environment variables or production startup. It does not
simulate Firestore indexes, network failures, or distributed contention.
"""
from copy import deepcopy
from datetime import datetime, timezone
from threading import RLock
from types import SimpleNamespace
import uuid
from firebase_admin import firestore


def resolve(value):
    if value is firestore.SERVER_TIMESTAMP:
        return datetime.now(timezone.utc)
    if isinstance(value, dict):
        return {k: resolve(v) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v) for v in value]
    return deepcopy(value)


class Snapshot:
    def __init__(self, ref, value):
        self.reference, self.id = ref, ref.id
        self.exists = value is not None
        self.value = resolve(value)
    def to_dict(self):
        return resolve(self.value)


class Reference:
    def __init__(self, db, collection, ident):
        self.db, self.collection_name, self.id = db, collection, ident
        self.path = f"{collection}/{ident}"
    def get(self, transaction=None):
        return Snapshot(self, self.db.data.get(self.path))
    def set(self, value, merge=False):
        with self.db.lock:
            self.db.data[self.path] = {**(self.db.data.get(self.path, {}) if merge else {}), **resolve(value)}
    def create(self, value):
        if self.path in self.db.data:
            raise ValueError("Document exists")
        self.set(value)
    def update(self, value):
        if self.path not in self.db.data:
            raise ValueError("Document missing")
        self.set(value, merge=True)
    def delete(self):
        self.db.data.pop(self.path, None)
    def collections(self):
        prefix = self.path + "/"
        names = {path[len(prefix):].split("/")[0] for path in self.db.data if path.startswith(prefix)}
        return [self.db.collection(prefix+name) for name in names]


class Query:
    def __init__(self, db, name, filters=(), ordering=(), count=None, cursor=None, fields=None):
        self.db, self.name, self.filters, self.ordering, self.count, self.cursor = db, name, filters, ordering, count, cursor
        self.fields = fields
    def copy(self, **changes):
        args = dict(filters=self.filters, ordering=self.ordering, count=self.count, cursor=self.cursor, fields=self.fields)
        return Query(self.db, self.name, **{**args, **changes})
    def document(self, ident=None):
        return Reference(self.db, self.name, ident or uuid.uuid4().hex)
    def add(self, data):
        ref = self.document()
        ref.set(data)
        return None, ref
    def where(self, field, operator, value):
        return self.copy(filters=(*self.filters, (field, operator, value)))
    def order_by(self, field, direction="ASCENDING"):
        return self.copy(ordering=(*self.ordering, (field, direction)))
    def limit(self, count):
        return self.copy(count=count)
    def start_after(self, snapshot):
        return self.copy(cursor=snapshot.id)
    def select(self, fields):
        return self.copy(fields=fields)
    def stream(self):
        prefix = self.name + "/"
        records = [Snapshot(Reference(self.db, self.name, path[len(prefix):]), data) for path, data in self.db.data.items()
                   if path.startswith(prefix) and "/" not in path[len(prefix):]]
        for field, operator, value in self.filters:
            def matches(row):
                current = row.value.get(field)
                if current is None:
                    return False
                if operator == "==": return current == value
                if operator == ">=": return current >= value
                if operator == "<": return current < value
                raise ValueError(operator)
            records = list(filter(matches, records))
        for field, direction in reversed(self.ordering):
            records.sort(key=lambda row: row.id if field == "__name__" else row.value.get(field), reverse=direction == "DESCENDING")
        if self.cursor:
            ids = [row.id for row in records]
            records = records[ids.index(self.cursor)+1:] if self.cursor in ids else []
        if self.count:
            records = records[:self.count]
        if self.fields is not None:
            records = [Snapshot(row.reference, {key: row.value[key] for key in self.fields if key in row.value})
                       for row in records]
        return iter(records)
    def sum(self, field, alias=None):
        return SimpleNamespace(get=lambda: [[SimpleNamespace(value=sum(row.value.get(field, 0) for row in self.stream()))]])


class Transaction:
    def __init__(self, db): self.db, self.writes = db, []
    def get(self, ref): return ref.stream() if isinstance(ref, Query) else ref.get(transaction=self)
    def set(self, ref, data, merge=False): self.writes.append(lambda: ref.set(data, merge))
    def update(self, ref, data): self.writes.append(lambda: ref.update(data))
    def delete(self, ref): self.writes.append(ref.delete)


class MemoryDB:
    def __init__(self): self.data, self.lock = {}, RLock()
    def collection(self, name): return Query(self, name)
    def get_all(self, references, field_paths=None, transaction=None):
        with self.lock:
            for reference in references:
                data = self.data.get(reference.path)
                if data is not None and field_paths is not None:
                    data = {field: data[field] for field in field_paths if field in data}
                yield Snapshot(reference, data)
    def transaction(self): return Transaction(self)
    def collections(self): return [self.collection(name) for name in {path.split("/")[0] for path in self.data}]


def atomic(db, callback):
    with db.lock:
        tx = db.transaction()
        result = callback(tx)
        before = deepcopy(db.data)
        try:
            for write in tx.writes: write()
        except Exception:
            db.data = before
            raise
        return result
