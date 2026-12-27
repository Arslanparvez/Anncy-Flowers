"""The current Anncy register: one company, three customer-specific bill catalogues.

Amounts are integer fils (1 KWD = 1,000 fils). Include zero-quantity bill rows:
they are valid sale items. Keep customer-specific names and barcodes exactly as
printed, since the supplied bills reuse some barcodes for different descriptions.
The Trolley-stamped bill belongs to Trolley. Al Multaa receives a 25% automatic
discount on register sales.
"""
from copy import deepcopy

CHANNEL_ID = "anncy"
CASH_SELL_PREFIX = "CS"
CASH_SELL_OWNER = "register/cash-sell"
CUSTOMER_HEADER_REFERENCES = {"anncy-saad": "2186"}
CATALOGUE_COLLECTION = "pos_company_catalogues"
COMPANY = {"id": CHANNEL_ID, "name_en": "Anncy Flowers", "name_ar": "أنسي للزهور"}


def product(ident, en, ar, barcode, price):
    return {"id": ident, "name_en": en, "name_ar": ar, "barcode": barcode,
            "sale_price_fils": price, "unit": "piece"}


CUSTOMERS = [
    {"id": "anncy-trolley", "name_en": "Trolley", "name_ar": "ترولي", "prefix": "TRL",
     "discount_bps": 0, "products": [
         product("trolley-bouquet-rose", "Bouquet rose", "باقة ورد", "895060123598", 8093),
         product("trolley-baby-rose", "Baby Rose Bouquet", "باقة بيبي روز", "895060123765", 6175),
         product("trolley-rose-1", "Rose 1", "وردة واحدة", "895060123611", 1073),
         product("trolley-bouquet-crazy", "Bouquet Crazy", "باقة كريزي", "895060123758", 3575),
     ]},
    {"id": "anncy-mutlaa", "name_en": "Jamaya Al Multaa City", "name_ar": "جمعية المطلاع التعاونية", "prefix": "MLT",
     "discount_bps": 2500, "products": [
         product("mutlaa-zohour-banch", "Zohour Banch", "زهور ليليم", "895060123734", 4500),
         product("mutlaa-craz-bouquet", "Craz Bouquet", "كرز", "895060123741", 5450),
         product("mutlaa-rose-bouquet", "Rose Bouquet", "جوري", "895060123758", 6250),
         product("mutlaa-baby-rose", "Baby Rose bouquet", "بيبي", "895060123765", 6250),
         product("mutlaa-rose-habbah", "Rose Habbah", "حبة ورد", "895060123789", 900),
         product("mutlaa-balloon", "Balloon", "بالون", "895060123772", 900),
     ]},
    {"id": "anncy-saad", "name_en": "Jamaya Madinat Saad Al Abdullah Cooperative Society",
     "name_ar": "جمعية مدينة سعد العبدالله التعاونية", "prefix": "SAA",
     "discount_bps": 0, "products": [
         product("saad-astomeriya", "Astomeriya", "زهور الاستوميريا", "895060123727", 3400),
         product("saad-rose-baby", "Rose baby", "زهور البيبي روز", "895060123765", 4000),
         product("saad-crazy", "Crazy", "زهور الكرز", "895060123741", 3000),
         product("saad-roses", "Roses", "زهور الجوري", "895060123758", 3350),
         product("saad-liliyem", "Liliyem", "زهور ليليم", "895060123734", 4500),
     ]},
]
AUTOMATIC_DISCOUNTS = {row["id"]: row["discount_bps"] for row in CUSTOMERS}


def all_customers(db=None):
    """Original bill catalogues with saved prices, followed by added companies."""
    if db is None:
        from .core import get_db
        db = get_db()
    snapshots = list(db.collection(CATALOGUE_COLLECTION).limit(1001).stream())
    if len(snapshots) > 1000:
        from fastapi import HTTPException
        raise HTTPException(422, "Company catalogue exceeds 1000 companies; contact support")
    saved = {row.id: row.to_dict() for row in snapshots}
    built_in_ids = {row["id"] for row in CUSTOMERS}
    original = [_public_customer(row["id"], saved.get(row["id"], row)) for row in CUSTOMERS
                if saved.get(row["id"], row).get("active", True)]
    custom = [_public_customer(ident, data) for ident, data in saved.items()
              if ident not in built_in_ids and data.get("active", True)]
    return original + sorted(custom, key=lambda row: (row["name_en"].casefold(), row["id"]))


def _public_customer(ident, data):
    return {"id": ident, **{field: deepcopy(data.get(field, [] if field == "products" else ""))
            for field in ("name_en", "name_ar", "prefix", "products")},
            "discount_bps": AUTOMATIC_DISCOUNTS.get(ident, 0)}


def configuration(db=None):
    """Return independent copies so callers cannot mutate the configured prices."""
    return {"company": deepcopy(COMPANY), "channel_id": CHANNEL_ID, "customers": all_customers(db)}


def customer(ident, db=None, transaction=None):
    if not ident:
        return None
    if db is None:
        from .core import get_db
        db = get_db()
    snapshot = db.collection(CATALOGUE_COLLECTION).document(ident).get(transaction=transaction)
    return customer_from_catalogue(ident, snapshot.to_dict())


def customer_from_catalogue(ident, data):
    if data is None:
        data = next((row for row in CUSTOMERS if row["id"] == ident), None)
    return _public_customer(ident, data) if data and data.get("active", True) else None


# Initial database seed only. Branch selection and invoice names read Firestore.
CUSTOMER_BRANCHES = {
    "anncy-trolley": [
        {"id": "trolley-jaber-al-ali", "name_en": "Jaber Al Ali", "name_ar": "جابر العلي"},
        {"id": "trolley-fintas", "name_en": "Fintas", "name_ar": "الفنطاس"},
        {"id": "trolley-adan", "name_en": "Adan", "name_ar": "العدان"},
        {"id": "trolley-hattin", "name_en": "Hattin", "name_ar": "حطين"},
        {"id": "trolley-sa-1211", "name_en": "SA 1211", "name_ar": "SA 1211"},
        {"id": "trolley-jaber-al-ahmad", "name_en": "Jaber Al Ahmad", "name_ar": "جابر الأحمد"},
        {"id": "trolley-zahara", "name_en": "Zahara", "name_ar": "الزهرة"},
        {"id": "trolley-masayeal", "name_en": "Masayeal", "name_ar": "المسايل"},
        {"id": "trolley-oyoun", "name_en": "Oyoun", "name_ar": "العيون"},
        {"id": "trolley-sabahiya", "name_en": "Sabahiya", "name_ar": "الصباحية"},
        {"id": "trolley-masila", "name_en": "Masila", "name_ar": "المسيلة"},
        {"id": "trolley-hospital-ship", "name_en": "Hospital Ship", "name_ar": "المستشفى السفينة"},
        {"id": "trolley-jahara", "name_en": "Jahara", "name_ar": "الجهراء"},
        {"id": "trolley-sabah-salem", "name_en": "Sabah Salem", "name_ar": "صباح السالم"},
        {"id": "trolley-salmiya-4", "name_en": "Salmiya - 4", "name_ar": "السالمية - 4"},
        {"id": "trolley-salmiya-5", "name_en": "Salmiya - 5", "name_ar": "السالمية - 5"},
        {"id": "trolley-west-abdulla-mubarak", "name_en": "West Abdulla Mubarak", "name_ar": "غرب عبد الله المبارك"},
        {"id": "trolley-abdulla-mubarak", "name_en": "Abdulla Mubarak", "name_ar": "عبد الله المبارك"},
        {"id": "trolley-mubarak-al-kabeer", "name_en": "Mubarak Al Kabeer", "name_ar": "مبارك الكبير"},
        {"id": "trolley-mishref", "name_en": "Mishref", "name_ar": "مشرف"},
    ],
    "anncy-mutlaa": [
        {"id": "mutlaa-n6", "name_en": "N6", "name_ar": "N6"},
        {"id": "mutlaa-n9", "name_en": "N9", "name_ar": "N9"},
        {"id": "mutlaa-n10", "name_en": "N10", "name_ar": "N10"},
        {"id": "mutlaa-n11", "name_en": "N11", "name_ar": "N11"},
        {"id": "mutlaa-n8", "name_en": "N8", "name_ar": "N8"},
    ],
}
