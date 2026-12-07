"""Multi-source product feed ETL pipeline (JSON / CSV / XML -> SQLite)."""

from __future__ import annotations

import csv
import json
import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = BASE_DIR / "db.sqlite3"


@dataclass
class CleanOffer:
    """Normalized product offer ready for database loading."""

    sku: str
    title: str
    brand: str
    category: str
    merchant: str
    price: float
    currency: str
    size: str
    stock: int


def extract_json(path: Path, merchant: str) -> list[dict]:
    """Extract raw product dicts from a JSON feed."""
    items = json.loads(path.read_text(encoding="utf-8"))
    for item in items:
        item["merchant"] = merchant
    return items


def extract_csv(path: Path, merchant: str) -> list[dict]:
    """Extract raw product dicts from a CSV feed."""
    with path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["merchant"] = merchant
    return rows


def extract_xml(path: Path, merchant: str) -> list[dict]:
    """Extract raw product dicts from an XML feed."""
    root = ET.parse(path).getroot()
    items = []
    for node in root.findall("item"):
        record = {child.tag: (child.text or "") for child in node}
        record["merchant"] = merchant
        items.append(record)
    return items


def clean_record(raw: dict) -> tuple[CleanOffer | None, str | None]:
    """Validate and normalize one raw feed record.

    Returns (CleanOffer, None) when valid, or (None, error_reason) when invalid.
    """
    sku = str(raw.get("sku") or "").strip().upper()
    if not sku:
        return None, "missing_sku"

    title = " ".join(str(raw.get("title") or "").split())
    brand = " ".join(str(raw.get("brand") or "").split()).title()
    category = str(raw.get("category") or "Uncategorized").strip().title()
    merchant = str(raw.get("merchant") or "unknown").strip()
    currency = str(raw.get("currency") or "USD").strip().upper()
    size = str(raw.get("size") or "").strip()

    try:
        price = float(raw.get("price"))
    except (TypeError, ValueError):
        return None, f"invalid_price:{raw.get('price')}"
    if price <= 0:
        return None, f"non_positive_price:{price}"

    try:
        stock = int(raw.get("stock", 0))
    except (TypeError, ValueError):
        return None, f"invalid_stock:{raw.get('stock')}"
    if stock < 0:
        return None, f"negative_stock:{stock}"

    return (
        CleanOffer(
            sku=sku,
            title=title,
            brand=brand,
            category=category,
            merchant=merchant,
            price=round(price, 2),
            currency=currency,
            size=size,
            stock=stock,
        ),
        None,
    )


def init_schema(conn: sqlite3.Connection) -> None:
    """Create normalized products, merchant_offers, and etl_errors tables."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS products (
            sku TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            brand TEXT NOT NULL,
            category TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS merchant_offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL,
            merchant TEXT NOT NULL,
            price REAL NOT NULL,
            currency TEXT NOT NULL,
            size TEXT NOT NULL,
            stock INTEGER NOT NULL,
            UNIQUE(sku, merchant),
            FOREIGN KEY(sku) REFERENCES products(sku)
        );

        CREATE TABLE IF NOT EXISTS etl_errors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            merchant TEXT NOT NULL,
            raw_payload TEXT NOT NULL,
            reason TEXT NOT NULL
        );
        """
    )


def load_records(conn: sqlite3.Connection, raw_records: Iterable[dict]) -> dict[str, int]:
    """Transform and load raw records into SQLite with deduplication & error logging."""
    stats = {"loaded": 0, "rejected": 0}
    conn.execute("DELETE FROM etl_errors")

    for raw in raw_records:
        cleaned, err = clean_record(raw)
        if err is not None or cleaned is None:
            stats["rejected"] += 1
            conn.execute(
                "INSERT INTO etl_errors (merchant, raw_payload, reason) VALUES (?, ?, ?)",
                (str(raw.get("merchant") or "unknown"), json.dumps(raw, ensure_ascii=False), err or "unknown"),
            )
            continue

        # Deduplicate product master record by SKU
        conn.execute(
            """
            INSERT INTO products (sku, title, brand, category)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(sku) DO UPDATE SET
                title = excluded.title,
                brand = excluded.brand,
                category = excluded.category
            """,
            (cleaned.sku, cleaned.title, cleaned.brand, cleaned.category),
        )

        # Upsert merchant offer by (sku, merchant)
        conn.execute(
            """
            INSERT INTO merchant_offers (sku, merchant, price, currency, size, stock)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(sku, merchant) DO UPDATE SET
                price = excluded.price,
                currency = excluded.currency,
                size = excluded.size,
                stock = excluded.stock
            """,
            (cleaned.sku, cleaned.merchant, cleaned.price, cleaned.currency, cleaned.size, cleaned.stock),
        )
        stats["loaded"] += 1

    conn.commit()
    return stats


def query_price_comparison(conn: sqlite3.Connection) -> list[tuple]:
    """Run SQL JOIN + GROUP BY to compute min/max price and merchant count per product."""
    sql = """
    SELECT
        p.sku,
        p.brand,
        p.title,
        COUNT(o.id) AS merchant_count,
        MIN(o.price) AS min_price,
        MAX(o.price) AS max_price
    FROM products p
    LEFT JOIN merchant_offers o ON p.sku = o.sku
    GROUP BY p.sku, p.brand, p.title
    ORDER BY min_price ASC;
    """
    return conn.execute(sql).fetchall()


def run_pipeline() -> None:
    """Execute full Extract -> Transform -> Load -> Query demo."""
    raw_records = (
        extract_json(DATA_DIR / "feed_a.json", merchant="Retailer_A")
        + extract_csv(DATA_DIR / "feed_b.csv", merchant="Retailer_B")
        + extract_xml(DATA_DIR / "feed_c.xml", merchant="Retailer_C")
    )

    with sqlite3.connect(DB_PATH) as conn:
        init_schema(conn)
        stats = load_records(conn, raw_records)
        summary = query_price_comparison(conn)
        errors = conn.execute("SELECT merchant, reason FROM etl_errors").fetchall()

    print(f"ETL Stats: loaded={stats['loaded']}, rejected={stats['rejected']}")
    print("\n--- Price Comparison (JOIN + GROUP BY) ---")
    for row in summary:
        print(row)
    print("\n--- Rejected Dirty Records ---")
    for err in errors:
        print(err)


if __name__ == "__main__":
    run_pipeline()
