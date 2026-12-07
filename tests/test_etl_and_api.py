"""Automated tests for ETL pipeline and Django REST APIs."""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import django
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "modesens_api.settings")
django.setup()

from django.conf import settings
from django.core.cache import cache
from django.test import Client

from etl.pipeline import (
    DATA_DIR,
    clean_record,
    extract_csv,
    extract_json,
    extract_xml,
    init_schema,
    load_records,
    query_price_comparison,
)


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Use an isolated temporary SQLite database and clean cache for each test."""
    db_file = tmp_path / "test_modesens.sqlite3"
    monkeypatch.setitem(settings.DATABASES["default"], "NAME", db_file)
    cache.clear()
    return db_file


def test_clean_record_normalizes_and_rejects_dirty_data() -> None:
    good, err = clean_record(
        {
            "sku": " nk-am90-blk ",
            "title": "  Nike   Air Max 90 ",
            "brand": "nike",
            "category": "shoes",
            "price": "129.99",
            "currency": "usd",
            "size": "42",
            "stock": "10",
            "merchant": "Retailer_A",
        }
    )
    assert err is None
    assert good is not None
    assert good.sku == "NK-AM90-BLK"
    assert good.title == "Nike Air Max 90"
    assert good.brand == "Nike"
    assert good.price == 129.99

    assert clean_record({"sku": "", "price": 100}) == (None, "missing_sku")
    assert clean_record({"sku": "X-1", "price": -10})[1] == "non_positive_price:-10.0"
    assert clean_record({"sku": "X-2", "price": "abc"})[1] == "invalid_price:abc"


def test_etl_pipeline_is_idempotent_and_joins_offers(temp_db: Path) -> None:
    raw = (
        extract_json(DATA_DIR / "feed_a.json", "Retailer_A")
        + extract_csv(DATA_DIR / "feed_b.csv", "Retailer_B")
        + extract_xml(DATA_DIR / "feed_c.xml", "Retailer_C")
    )

    with sqlite3.connect(temp_db) as conn:
        init_schema(conn)
        first = load_records(conn, raw)
        second = load_records(conn, raw)
        summary = query_price_comparison(conn)

    assert first == {"loaded": 6, "rejected": 3}
    assert second == {"loaded": 6, "rejected": 3}
    assert len(summary) == 3

    by_sku = {row[0]: row for row in summary}
    assert by_sku["GC-LOAF-BRN"][3] == 2  # merchant_count
    assert by_sku["GC-LOAF-BRN"][4] == 850.0  # min_price
    assert by_sku["GC-LOAF-BRN"][5] == 890.0  # max_price


def test_django_api_endpoints_and_cache(temp_db: Path) -> None:
    client = Client()

    # 1. Trigger ETL via POST /api/etl/run/
    run_resp = client.post("/api/etl/run/")
    assert run_resp.status_code == 200
    assert run_resp.json()["stats"] == {"loaded": 6, "rejected": 3}

    # 2. First GET /api/products/ -> MISS, second -> HIT
    resp1 = client.get("/api/products/")
    assert resp1.status_code == 200
    assert resp1["X-Cache"] == "MISS"
    assert resp1.json()["count"] == 3

    resp2 = client.get("/api/products/")
    assert resp2.status_code == 200
    assert resp2["X-Cache"] == "HIT"

    # 3. Filter by brand
    brand_resp = client.get("/api/products/?brand=Gucci")
    assert brand_resp.status_code == 200
    assert brand_resp.json()["count"] == 1
    assert brand_resp.json()["items"][0]["min_price"] == 850.0

    # 4. Product detail sorted by price ASC + 404 check
    detail_resp = client.get("/api/products/nk-am90-blk/")
    assert detail_resp.status_code == 200
    offers = detail_resp.json()["offers"]
    assert [o["price"] for o in offers] == [119.0, 129.99]

    not_found = client.get("/api/products/NON-EXISTENT/")
    assert not_found.status_code == 404

    # 5. ETL errors endpoint
    err_resp = client.get("/api/etl/errors/")
    assert err_resp.status_code == 200
    assert err_resp.json()["count"] == 3
