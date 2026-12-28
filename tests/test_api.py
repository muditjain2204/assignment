"""End-to-end API tests for Phase 1 FastAPI backend."""

from __future__ import annotations

import io

import fitz
from fastapi.testclient import TestClient

from handwriting import api
from helpers import fill_template_synthetic


def test_api_end_to_end(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(api, "PROFILES_ROOT", tmp_path / "profiles")
    client = TestClient(api.app)

    # 1. Health
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    # 2. Download template PDF (default v2 = 2 pages; v1 = 1 page)
    r = client.get("/template?fmt=pdf")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    doc = fitz.open(stream=r.content, filetype="pdf")
    assert len(doc) == 2
    doc.close()

    r_v1 = client.get("/template?fmt=pdf&version=v1")
    assert r_v1.status_code == 200
    doc_v1 = fitz.open(stream=r_v1.content, filetype="pdf")
    assert len(doc_v1) == 1
    doc_v1.close()

    # 3. Upload filled template -> extract profile
    filled, _ = fill_template_synthetic(ink_color=(22, 42, 118))
    buf = io.BytesIO()
    filled.save(buf, format="PNG")
    buf.seek(0)

    r = client.post(
        "/profiles/extract",
        files={"file": ("filled.png", buf.getvalue(), "image/png")},
        data={"name": "alice"},
    )
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["extracted_count"] == 100
    assert payload["unique_chars"] == 82
    profile_id = payload["profile_id"]

    # 4. Inspect profile
    r = client.get(f"/profiles/{profile_id}")
    assert r.status_code == 200
    assert r.json()["total_glyphs"] == 100

    # 5. Render text -> PDF
    r = client.post(
        "/render",
        data={
            "profile_id": profile_id,
            "text": "Hello Alice! 2 + 2 = 4.",
            "paper": "lined",
            "ink": "blue",
            "jitter": "0.0",
        },
    )
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["x-total-pages"] == "1"
    assert r.headers["x-missing-chars"] == "0"

    out_doc = fitz.open(stream=r.content, filetype="pdf")
    assert len(out_doc) == 1
    out_doc.close()

    # 6. Frontend HTML & static asset served cleanly
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "Handwriting Studio" in r_idx.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200

    # 7. Profile list & contact sheet image
    r_list = client.get("/profiles")
    assert r_list.status_code == 200
    assert any(p["profile_id"] == profile_id for p in r_list.json()["profiles"])
    r_cs = client.get(f"/profiles/{profile_id}/contact-sheet")
    assert r_cs.status_code == 200
    assert r_cs.headers["content-type"] == "image/png"

    # 8. Rich preview render (head-to-tail cursive + custom hex ink + warm paper grain)
    r_prev = client.post(
        "/render/preview",
        data={
            "profile_id": profile_id,
            "text": "Hello Alice! Testing cursive flow.",
            "paper": "warm",
            "paper_grain": "true",
            "ink": "#5c5652",
            "cursive_connect": "true",
            "char_gap": "0.35",
            "word_space": "2.1",
            "overlap": "0.0",
        },
    )
    assert r_prev.status_code == 200, r_prev.text
    prev_data = r_prev.json()
    assert prev_data["total_pages"] == 1
    assert prev_data["missing_chars"] == {}
    assert client.get(prev_data["page_urls"][0]).status_code == 200
    r_dl = client.get(prev_data["pdf_url"])
    assert r_dl.status_code == 200
    assert r_dl.headers["content-type"] == "application/pdf"

    # 9. Delete profile
    r_del = client.delete(f"/profiles/{profile_id}")
    assert r_del.status_code == 200
    assert client.get(f"/profiles/{profile_id}").status_code == 404
