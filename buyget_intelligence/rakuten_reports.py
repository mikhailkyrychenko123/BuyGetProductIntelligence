"""Import normalized Rakuten Signature Orders rows without shopper data."""

import csv
import io
import re
from datetime import date
from decimal import Decimal


FIELDS = ("transaction_id", "date", "mid", "sku", "currency", "sales", "commission")


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rakuten_report_rows (
        site_id TEXT NOT NULL, sid TEXT NOT NULL, transaction_id TEXT NOT NULL,
        report_date TEXT NOT NULL, mid TEXT NOT NULL, sku TEXT NOT NULL, currency TEXT NOT NULL,
        sales_minor INTEGER NOT NULL, commission_minor INTEGER NOT NULL,
        PRIMARY KEY (site_id, sid, transaction_id)
    )""")


def import_rows(db, site, sid, raw):
    if not isinstance(raw, str):
        raise ValueError("Paste CSV rows from the Rakuten report template.")
    reader = csv.DictReader(io.StringIO(raw.lstrip("\ufeff")))
    if reader.fieldnames != list(FIELDS):
        raise ValueError("Expected these CSV headers: " + ", ".join(FIELDS))
    records = []
    seen = set()
    for number, row in enumerate(reader, 2):
        tid, day, mid, sku, currency, sales, commission = (row[field] or "" for field in FIELDS)
        try:
            if (None in row or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", tid) or tid in seen
                    or not re.fullmatch(r"[0-9]{1,20}", mid) or not re.fullmatch(r"[A-Z]{3}", currency)
                    or len(sku) > 160 or not all(re.fullmatch(r"-?[0-9]{1,10}(?:\.[0-9]{1,4})?", amount) for amount in (sales, commission))):
                raise ValueError
            stamp = date.fromisoformat(day).isoformat()
        except ValueError:
            raise ValueError(f"Check transaction ID, date, MID, currency and amounts on row {number}.") from None
        seen.add(tid)
        records.append((site, sid, tid, stamp, mid, sku, currency,
                        int(Decimal(sales) * 10000), int(Decimal(commission) * 10000)))
    if not records:
        raise ValueError("The report has no transactions.")
    db.executemany("INSERT OR REPLACE INTO rakuten_report_rows VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", records)
    return len(records)
