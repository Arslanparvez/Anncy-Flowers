from .core import db

C = db.collection

def rows(q):
    return [{"id": d.id, **d.to_dict()} for d in q.stream()]

def kwd(x):
    return round(float(x), 3)
