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

    # 2. Download template PDF
    r = client.get("/template?fmt=pdf")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    doc = fitz.open(stream=r.content, filetype="pdf")
    assert len(doc) == 1
    doc.close()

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
