"""Fictional seed catalogue; no employee or customer personal data."""
from datetime import datetime, timezone


def seed(db):
    now = datetime.now(timezone.utc)
    def put(collection, ident, **data):
        db.collection(collection).document(ident).set({"schema_version": 2, "active": True, **data})
    put("warehouses", "main", name_en="Demo Central Warehouse", name_ar="المستودع المركزي التجريبي")
    put("warehouses", "shop", name_en="Demo Shop Stockroom", name_ar="مخزن المتجر التجريبي")
    channels = [
        ("trolley", "Trolley", "ترولي", "wholesale"), ("mutlaa", "Mutlaa Cooperative Society", "جمعية المطلاع", "wholesale"),
        ("saad", "Saad Al-Abdullah Cooperative Society", "جمعية سعد العبدالله", "wholesale"), ("city", "City Hyper", "سيتي هايبر", "wholesale"),
        ("store", "Physical store", "المتجر", "direct"), ("whatsapp", "WhatsApp", "واتساب", "direct"), ("direct", "Other direct sales", "مبيعات مباشرة أخرى", "direct"),
        *[(name.lower(), name, ar, "online") for name, ar in [("Talabat", "طلبات"), ("Keeta", "كيتا"), ("Jahez", "جاهز"), ("Snoonu", "سنونو"), ("Deliveroo", "ديليفرو"), ("Website", "موقع أنسي")]],
    ]
    for ident, en, ar, group in channels:
        put("channels", ident, name_en="ANNCY Website" if ident == "website" else en, name_ar=ar, group=group, commission_bps=0)
        put("branches", ident+"-demo", name_en=en+" · Demo branch", name_ar=ar+" · فرع تجريبي", channel_id=ident, warehouse_id="main")
    put("customers", "green-leaf", name_en="The Green Leaf (fictional)", name_ar="الورقة الخضراء (خيالي)", prefix="TGL")
    put("invoice_prefixes", "TGL", customer_id="green-leaf")
    put("suppliers", "demo-grower", name_en="Demo Bloom Grower", name_ar="مزرعة الزهور التجريبية")
    products = [
        ("joori-stem", "Joori stem", "ساق جوري", "raw", "stem", 250, 100),
        ("baby-bunch", "Baby Rose bunch", "حزمة بيبي روز", "raw", "bunch", 1800, 800),
        ("krez-bunch", "Krez bunch", "حزمة كرز", "raw", "bunch", 1700, 700),
        ("joori-bouquet", "Joori bouquet", "باقة جوري", "finished", "bouquet", 5500, 1300),
        ("joori-single", "Single Joori", "جوري مفرد", "finished", "piece", 750, 100),
        ("baby-bouquet", "Baby Rose bouquet", "باقة بيبي روز", "finished", "bouquet", 3500, 800),
        ("krez-bouquet", "Krez bouquet", "باقة كرز", "finished", "bouquet", 3200, 700),
    ]
    for n, (ident, en, ar, kind, unit, price, cost) in enumerate(products, 1):
        barcode = f"990000000{n:04d}"
        put("products", ident, name_en=en, name_ar=ar, kind=kind, unit=unit, category="Demo flowers", price_fils=price, cost_fils=cost, barcode=barcode, channel_id=None, branch_ids=[])
        put("product_barcodes", barcode, product_id=ident)
    for product, material, quantity in (("joori-bouquet", "joori-stem", 13000), ("joori-single", "joori-stem", 1000), ("baby-bouquet", "baby-bunch", 1000), ("krez-bouquet", "krez-bunch", 1000)):
        put("boms", product, version=1, components=[{"material_id": material, "qty_milli": quantity}])
