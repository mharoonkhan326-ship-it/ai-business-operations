"""Catalog discovery from supplied captions and files. No live social account is called."""

import base64
import io
import zipfile
from datetime import timedelta

from app.core.security import utcnow
from app.services.discovery import extract_product_text
from tests.test_platform import add_shirt, business_headers, create_business, register


def _headers(client, email: str, shop: str):
    register(client, email)
    business = create_business(client, shop)
    return business_headers(client, business["id"]), business


def _xlsx(rows: list[list[str]]) -> str:
    shared: list[str] = []
    sheet_rows = []
    for row_index, row in enumerate(rows, start=1):
        cells = []
        for column, value in enumerate(row, start=1):
            letter = chr(64 + column)
            if value.isdigit():
                cells.append(f'<c r="{letter}{row_index}"><v>{value}</v></c>')
            else:
                pointer = len(shared)
                shared.append(value)
                cells.append(f'<c r="{letter}{row_index}" t="s"><v>{pointer}</v></c>')
        sheet_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    string_items = "".join(f"<si><t>{item}</t></si>" for item in shared)
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{string_items}</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(sheet_rows)}</sheetData></worksheet>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as book:
        book.writestr("xl/sharedStrings.xml", shared_xml)
        book.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return base64.b64encode(buffer.getvalue()).decode()


def test_caption_extracts_price_discount_and_does_not_invent_stock_or_sku():
    found = extract_product_text("Black Shirt\nRs. 2,500\n20% OFF")
    assert found["name"] == "Black Shirt"
    assert found["price_minor"] == 250000
    assert found["discount_percent"] == 20
    assert found["sale_price_minor"] == 200000
    assert found["stock_quantity"] is None
    assert found["sku"] == ""
    assert "Confirm this" in found["offer"]["note"]
    assert found["offer"]["status"] == "pending"
    bogo = extract_product_text("Cotton Shirt\nBuy 1 Get 1 Free")
    assert bogo["offer"]["offer_type"] == "bogo"
    assert bogo["sale_price_minor"] is None


def test_old_promotional_post_stays_pending_and_expired_offer_cannot_activate(client):
    headers, _business = _headers(client, "offers@example.com", "Offer Shop")
    old = (utcnow() - timedelta(days=400)).isoformat()
    imported = client.post(
        "/api/discovery/imports",
        headers=headers,
        json={
            "platform": "instagram",
            "posts": [
                {
                    "post_id": "ig-old-1",
                    "text": "Black Shirt\nRs. 2,500\n20% OFF",
                    "url": "https://instagram.example/p/old",
                    "posted_at": old,
                },
                {
                    "post_id": "ig-expired-1",
                    "text": "Blue Shirt\nRs. 1,000\n10% OFF until 2020-01-01",
                    "posted_at": old,
                },
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    drafts = client.get("/api/discovery/drafts", headers=headers)
    assert drafts.status_code == 200
    by_name = {row["name"]: row for row in drafts.json()}
    assert by_name["Black Shirt"]["offer"]["status"] == "pending"
    assert "does not prove" in by_name["Black Shirt"]["offer"]["note"]
    assert by_name["Black Shirt"]["source_platform"] == "instagram"
    assert by_name["Black Shirt"]["source_post_url"] == "https://instagram.example/p/old"
    expired = by_name["Blue Shirt"]["offer"]
    assert expired["status"] == "expired"
    denied = client.post(f"/api/discovery/offers/{expired['id']}", headers=headers, json={"decision": "confirm"})
    assert denied.status_code == 400
    confirmed = client.post(
        f"/api/discovery/offers/{by_name['Black Shirt']['offer']['id']}",
        headers=headers,
        json={"decision": "confirm"},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    products = client.get("/api/products", headers=headers)
    assert products.json() == []


def test_duplicate_is_not_merged_and_verified_price_is_kept(client):
    headers, _business = _headers(client, "dup@example.com", "Dup Shop")
    existing = add_shirt(client, headers)
    imported = client.post(
        "/api/discovery/imports",
        headers=headers,
        json={
            "platform": "facebook",
            "posts": [
                {
                    "post_id": "fb-1",
                    "text": "Black Casual Shirt\nRs. 2,500\nSKU: SHIRT-BLK",
                    "url": "https://facebook.example/posts/1",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    drafts = client.get("/api/discovery/drafts?view=duplicates", headers=headers).json()
    assert len(drafts) == 1
    assert drafts[0]["duplicate"]["product_name"] == "Black Shirt"
    assert drafts[0]["duplicate"]["score"] == 100
    assert "Image similarity was not compared" in drafts[0]["duplicate"]["reason"]
    blocked = client.post(
        f"/api/discovery/drafts/{drafts[0]['id']}/decision",
        headers=headers,
        json={"action": "approve"},
    )
    assert blocked.status_code == 409
    kept = client.post(
        f"/api/discovery/duplicates/{drafts[0]['duplicate']['id']}",
        headers=headers,
        json={"action": "confirm_existing"},
    )
    assert kept.status_code == 200
    assert kept.json()["catalog_status"] == "already_in_store"
    again = client.get(f"/api/products/{existing['id']}", headers=headers)
    assert again.json()["price_minor"] == 230000


def test_owner_approval_creates_variants_and_bulk_skips_unknown_stock(client):
    headers, _business = _headers(client, "approve@example.com", "Approve Shop")
    imported = client.post(
        "/api/discovery/imports",
        headers=headers,
        json={
            "platform": "caption",
            "posts": [
                {
                    "post_id": "cap-1",
                    "text": "Green Shirt\nRs. 1,800\nSizes: Small, Medium, Large",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    draft_id = client.get("/api/discovery/drafts", headers=headers).json()[0]["id"]
    missing = client.post(
        f"/api/discovery/drafts/{draft_id}/decision",
        headers=headers,
        json={"action": "approve"},
    )
    assert missing.status_code == 400
    approved = client.post(
        f"/api/discovery/drafts/{draft_id}/decision",
        headers=headers,
        json={"action": "approve", "stock_by_size": {"Small": 1, "Medium": 2, "Large": 0}},
    )
    assert approved.status_code == 200, approved.text
    products = client.get("/api/products", headers=headers).json()
    assert products[0]["name"] == "Green Shirt"
    assert products[0]["price_minor"] == 180000
    assert {row["name"]: row["stock_quantity"] for row in products[0]["variants"]} == {
        "Small": 1,
        "Medium": 2,
        "Large": 0,
    }
    csv_job = client.post(
        "/api/discovery/imports/csv",
        headers=headers,
        json={"csv_text": "name,price,stock,sku\nBlue Notebook,500,4,NOTE-1\nRed Pen,100,,PEN-1\n"},
    )
    assert csv_job.status_code == 200, csv_job.text
    rows = client.get("/api/discovery/drafts", headers=headers).json()
    ids = [row["id"] for row in rows if row["catalog_status"] != "active"]
    bulk = client.post("/api/discovery/bulk-approve", headers=headers, json={"draft_ids": ids})
    assert bulk.status_code == 200, bulk.text
    assert len(bulk.json()["approved"]) == 1
    assert len(bulk.json()["skipped"]) == 1
    names = {row["name"] for row in client.get("/api/products", headers=headers).json()}
    assert "Blue Notebook" in names
    assert "Red Pen" not in names


def test_excel_import_and_pdf_refusal_and_owner_notice(client):
    headers, _business = _headers(client, "sheet@example.com", "Sheet Shop")
    imported = client.post(
        "/api/discovery/imports/xlsx",
        headers=headers,
        json={"content_base64": _xlsx([["name", "price", "stock", "sku"], ["Green Shirt", "500", "", "SHIRT-G"]])},
    )
    assert imported.status_code == 200, imported.text
    drafts = client.get("/api/discovery/drafts", headers=headers).json()
    assert drafts[0]["name"] == "Green Shirt"
    assert drafts[0]["price_minor"] == 50000
    assert drafts[0]["stock_quantity"] is None
    notices = client.get("/api/notifications", headers=headers)
    assert notices.status_code == 200
    assert any(item["type"] == "discovery" for item in notices.json())
    refused = client.post(
        "/api/discovery/imports/xlsx",
        headers=headers,
        json={"content_base64": base64.b64encode(b"%PDF-1.4 fake").decode()},
    )
    assert refused.status_code == 400
    assert refused.json()["code"] == "pdf_not_extracted"
    photo = client.post(
        "/api/discovery/imports/xlsx",
        headers=headers,
        json={"content_base64": base64.b64encode(b"\xff\xd8\xff fake-photo").decode()},
    )
    assert photo.status_code == 400
    assert photo.json()["code"] == "image_needs_model"


def _text_pdf(text: str) -> bytes:
    parts: list[bytes] = [b"%PDF-1.4\n"]
    offsets = [0]

    def add(value: str) -> None:
        parts.append(value.encode("latin1"))

    def obj(number: int, body: str) -> None:
        offsets.append(sum(len(part) for part in parts))
        add(f"{number} 0 obj\n{body}\nendobj\n")

    obj(1, "<< /Type /Catalog /Pages 2 0 R >>")
    obj(2, "<< /Type /Pages /Count 1 /Kids [3 0 R] >>")
    obj(3, "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>")
    obj(4, f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
    obj(5, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    xref = sum(len(part) for part in parts)
    add("xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        add(f"{offset:010d} 00000 n \n")
    add(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n")
    return b"".join(parts)


def test_a_text_pdf_becomes_a_draft(client):
    headers, _business = _headers(client, "pdf@example.com", "PDF Shop")
    raw = _text_pdf("BT /F1 12 Tf 20 100 Td (Blue Notebook) Tj 0 -20 Td (Rs. 500) Tj 0 -20 Td (Stock: 2) Tj ET")
    imported = client.post(
        "/api/discovery/imports/xlsx",
        headers=headers,
        json={"content_base64": base64.b64encode(raw).decode()},
    )
    assert imported.status_code == 200, imported.text
    drafts = client.get("/api/discovery/drafts", headers=headers).json()
    assert drafts[0]["name"]
    assert "Notebook" in drafts[0]["name"] or "Blue" in drafts[0]["name"]


def test_repeat_import_is_idempotent_and_large_runs_are_capped(client):
    headers, _business = _headers(client, "jobs@example.com", "Job Shop")
    payload = {
        "platform": "caption",
        "posts": [{"post_id": "same-1", "text": "Desk Lamp\nRs. 3,000\nStock: 2\nSKU: LAMP-1"}],
    }
    first = client.post("/api/discovery/imports", headers=headers, json=payload)
    second = client.post("/api/discovery/imports", headers=headers, json=payload)
    assert first.json()["created"] == 1
    assert second.json()["skipped"] == 1
    assert len(client.get("/api/discovery/drafts", headers=headers).json()) == 1
    too_many = client.post(
        "/api/discovery/imports",
        headers=headers,
        json={"platform": "caption", "posts": [{"post_id": f"n-{i}", "text": f"Item {i}\nRs. 10"} for i in range(101)]},
    )
    assert too_many.status_code == 400
    batch = client.post(
        "/api/discovery/imports",
        headers=headers,
        json={
            "platform": "caption",
            "posts": [{"post_id": f"b-{i}", "text": f"Cup {i}\nRs. 10\nStock: 1"} for i in range(30)],
        },
    )
    assert batch.status_code == 200, batch.text
    assert batch.json()["processed_count"] == 30
    jobs = client.get("/api/discovery/jobs", headers=headers).json()
    assert jobs[0]["processed_count"] == 30


def test_unauthorized_source_does_not_fetch_and_tenants_are_isolated(client):
    headers, _business = _headers(client, "iso-a@example.com", "Shop A")
    other_business = create_business(client, "Shop B")
    other = business_headers(client, other_business["id"])
    source = client.post("/api/discovery/sources", headers=headers, json={"platform": "instagram"})
    assert source.status_code == 200, source.text
    assert source.json()["status"] == "authorization_required"
    sync = client.post(f"/api/discovery/sources/{source.json()['id']}/sync", headers=headers)
    assert sync.status_code == 409
    assert "does not fetch" in sync.json()["detail"].lower() or "permission" in sync.json()["detail"].lower()
    client.post(
        "/api/discovery/imports",
        headers=headers,
        json={"platform": "caption", "posts": [{"post_id": "a-1", "text": "Shop A Mug\nRs. 100"}]},
    )
    assert client.get("/api/discovery/drafts", headers=other).json() == []
    summary = client.get("/api/discovery/summary", headers=headers).json()
    assert summary["discovered"] == 1
    assert any("stock" in notice["text"] for notice in summary["notices"])


def test_catalog_status_changes_what_the_assistant_claims(client):
    headers, _business = _headers(client, "status@example.com", "Status Shop")
    created = client.post(
        "/api/products",
        headers=headers,
        json={
            "name": "Red Mug",
            "sku": "MUG-RED",
            "price_minor": 150000,
            "stock_quantity": 4,
        },
    )
    assert created.status_code == 200, created.text
    product_id = created.json()["id"]
    for status, snippet in (
        ("out_of_stock", "currently out of stock"),
        ("discontinued", "no longer sold"),
        ("temporarily_unavailable", "temporarily unavailable"),
        ("pending_verification", "not verified"),
    ):
        changed = client.post(
            f"/api/discovery/products/{product_id}/status",
            headers=headers,
            json={"status": status},
        )
        assert changed.status_code == 200, changed.text
        reply = client.post("/api/ai/simulate", headers=headers, json={"message": "Do you have a red mug?"})
        assert reply.status_code == 200, reply.text
        assert snippet in reply.json()["reply"].lower()
        assert "1,500.00" not in reply.json()["reply"]
