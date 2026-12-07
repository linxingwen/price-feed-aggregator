"""RESTful JSON views for product comparison and ETL monitoring."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from etl.pipeline import (
    DATA_DIR,
    extract_csv,
    extract_json,
    extract_xml,
    init_schema,
    load_records,
)


def _get_db_path() -> Path:
    return Path(settings.DATABASES["default"]["NAME"])


def _ensure_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_get_db_path())
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    return conn


@require_GET
def product_list(request: HttpRequest) -> JsonResponse:
    """List aggregated products with min/max prices; supports ?brand= and ?q= filters."""
    brand = (request.GET.get("brand") or "").strip()
    keyword = (request.GET.get("q") or "").strip()
    cache_key = f"products:{brand.lower()}:{keyword.lower()}"

    cached = cache.get(cache_key)
    if cached is not None:
        resp = JsonResponse({"count": len(cached), "items": cached})
        resp["X-Cache"] = "HIT"
        return resp

    clauses = []
    params: list[str] = []
    if brand:
        clauses.append("LOWER(p.brand) = LOWER(?)")
        params.append(brand)
    if keyword:
        clauses.append("(LOWER(p.title) LIKE LOWER(?) OR LOWER(p.sku) LIKE LOWER(?))")
        like_val = f"%{keyword}%"
        params.extend([like_val, like_val])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
    SELECT
        p.sku,
        p.brand,
        p.title,
        p.category,
        COUNT(o.id) AS merchant_count,
        MIN(o.price) AS min_price,
        MAX(o.price) AS max_price
    FROM products p
    LEFT JOIN merchant_offers o ON p.sku = o.sku
    {where_sql}
    GROUP BY p.sku, p.brand, p.title, p.category
    ORDER BY min_price ASC;
    """

    with _ensure_db() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    cache.set(cache_key, rows, timeout=60)
    resp = JsonResponse({"count": len(rows), "items": rows})
    resp["X-Cache"] = "MISS"
    return resp


@require_GET
def product_detail(request: HttpRequest, sku: str) -> JsonResponse:
    """Return one product's master metadata and sorted merchant offers."""
    norm_sku = sku.strip().upper()
    with _ensure_db() as conn:
        prod = conn.execute(
            "SELECT sku, brand, title, category FROM products WHERE sku = ?",
            (norm_sku,),
        ).fetchone()
        if prod is None:
            return JsonResponse({"error": "product_not_found", "sku": norm_sku}, status=404)

        offers = conn.execute(
            """
            SELECT merchant, price, currency, size, stock
            FROM merchant_offers
            WHERE sku = ?
            ORDER BY price ASC
            """,
            (norm_sku,),
        ).fetchall()

    return JsonResponse(
        {
            "product": dict(prod),
            "offers": [dict(o) for o in offers],
        }
    )


@require_GET
def etl_errors(request: HttpRequest) -> JsonResponse:
    """Return rejected dirty records recorded during the latest ETL run."""
    with _ensure_db() as conn:
        rows = conn.execute(
            "SELECT id, merchant, raw_payload, reason FROM etl_errors ORDER BY id ASC"
        ).fetchall()
    items = [
        {
            "id": r["id"],
            "merchant": r["merchant"],
            "reason": r["reason"],
            "raw_payload": json.loads(r["raw_payload"]),
        }
        for r in rows
    ]
    return JsonResponse({"count": len(items), "items": items})


@csrf_exempt
@require_POST
def etl_run(request: HttpRequest) -> JsonResponse:
    """Trigger ETL sync from data feeds, refresh DB, and clear API cache."""
    raw_records = (
        extract_json(DATA_DIR / "feed_a.json", merchant="Retailer_A")
        + extract_csv(DATA_DIR / "feed_b.csv", merchant="Retailer_B")
        + extract_xml(DATA_DIR / "feed_c.xml", merchant="Retailer_C")
    )
    with _ensure_db() as conn:
        stats = load_records(conn, raw_records)
    cache.clear()
    return JsonResponse({"status": "ok", "stats": stats})
