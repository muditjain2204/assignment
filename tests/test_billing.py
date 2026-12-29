"""Tests for zero-cost SQLite billing, Razorpay signatures, webhooks, 402 paywall & auto-refund."""

from __future__ import annotations

import hashlib
import hmac
import io
import json

import pytest
from fastapi.testclient import TestClient

from handwriting import api
from handwriting.ai_provider import AIProviderError, UnconfiguredProvider
from handwriting.billing import (
    BillingStore,
    verify_razorpay_payment_signature,
    verify_razorpay_webhook_signature,
)
from helpers import fill_template_synthetic


def _setup_client_and_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "PROFILES_ROOT", tmp_path / "profiles")
    store = BillingStore(tmp_path / "billing.db")
    monkeypatch.setattr(api, "BILLING_STORE", store)
    client = TestClient(api.app)

    filled, _ = fill_template_synthetic(ink_color=(22, 42, 118))
    buf = io.BytesIO()
    filled.save(buf, format="PNG")
    r = client.post(
        "/profiles/extract",
        files={"file": ("filled.png", buf.getvalue(), "image/png")},
        data={"name": "billing_test"},
    )
    assert r.status_code == 200
    profile_id = r.json()["profile_id"]
    return client, store, profile_id


def test_razorpay_hmac_signature_helpers() -> None:
    secret = "test_rzp_secret_123"
    order_id = "order_ABC"
    payment_id = "pay_XYZ"
    good_sig = hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

    assert verify_razorpay_payment_signature(order_id, payment_id, good_sig, secret=secret)
    assert not verify_razorpay_payment_signature(order_id, payment_id, "bad_sig", secret=secret)
    assert not verify_razorpay_payment_signature(order_id, "pay_TAMPERED", good_sig, secret=secret)

    raw = b'{"event":"payment.captured"}'
    wh_secret = "wh_secret_456"
    good_wh = hmac.new(wh_secret.encode(), raw, hashlib.sha256).hexdigest()
    assert verify_razorpay_webhook_signature(raw, good_wh, webhook_secret=wh_secret)
    assert not verify_razorpay_webhook_signature(raw, "wrong", webhook_secret=wh_secret)
    assert not verify_razorpay_webhook_signature(raw + b" ", good_wh, webhook_secret=wh_secret)


def test_paywall_402_sandbox_checkout_idempotency_and_debit(tmp_path, monkeypatch) -> None:
    client, store, profile_id = _setup_client_and_profile(tmp_path, monkeypatch)

    # 1. Plans default to zero-cost sandbox mode
    r_plans = client.get("/billing/plans")
    assert r_plans.status_code == 200
    plans_data = r_plans.json()
    assert plans_data["payment_mode"] == "sandbox"
    assert plans_data["provider"]["is_sandbox"] is True
    assert len(plans_data["plans"]) == 3

    # 2. Create user wallet (0 credits)
    r_u = client.post("/billing/demo-user", data={"email": "mudit@test.dev", "name": "Mudit"})
    assert r_u.status_code == 200
    user_id = r_u.json()["user"]["user_id"]
    assert r_u.json()["user"]["credits"] == 0

    # 3. Calling /render/ai-pro with 0 credits MUST return HTTP 402 Payment Required
    r_blocked = client.post(
        "/render/ai-pro",
        data={"user_id": user_id, "profile_id": profile_id, "text": "Hello paid world!"},
    )
    assert r_blocked.status_code == 402
    assert r_blocked.json()["credits_required"] == 1
    assert r_blocked.json()["credits_available"] == 0

    # 4. Create sandbox order for Starter Pack (20 credits) & verify idempotently
    r_ord = client.post("/billing/create-order", data={"user_id": user_id, "plan_id": "starter_pack"})
    assert r_ord.status_code == 200
    order_id = r_ord.json()["order_id"]
    assert order_id.startswith("sandbox_order_")

    r_ver1 = client.post(
        "/billing/verify-payment",
        data={"order_id": order_id, "payment_id": "sandbox_pay_1", "signature": ""},
    )
    assert r_ver1.status_code == 200
    assert r_ver1.json()["already_settled"] is False
    assert r_ver1.json()["credits"] == 20

    # Replaying verify-payment MUST NOT double-credit!
    r_ver2 = client.post(
        "/billing/verify-payment",
        data={"order_id": order_id, "payment_id": "sandbox_pay_1", "signature": ""},
    )
    assert r_ver2.status_code == 200
    assert r_ver2.json()["already_settled"] is True
    assert r_ver2.json()["credits"] == 20

    # 5. Now /render/ai-pro succeeds and atomically deducts exactly 1 credit!
    r_ok = client.post(
        "/render/ai-pro",
        data={"user_id": user_id, "profile_id": profile_id, "text": "Hello paid world!"},
    )
    assert r_ok.status_code == 200, r_ok.text
    ai_data = r_ok.json()
    assert ai_data["credits_used"] == 1
    assert ai_data["credits_remaining"] == 19
    assert client.get(ai_data["pdf_url"]).status_code == 200

    # 6. Verify ledger records both purchase (+20) and render (-1)
    wallet = client.get(f"/billing/wallet?user_id={user_id}").json()
    assert wallet["user"]["credits"] == 19
    deltas = [entry["delta"] for entry in wallet["ledger"]]
    assert 20 in deltas and -1 in deltas


def test_webhook_signature_and_idempotent_settlement(tmp_path, monkeypatch) -> None:
    client, store, _ = _setup_client_and_profile(tmp_path, monkeypatch)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "my_wh_secret")

    user = store.get_or_create_user("buyer@test.dev", "Buyer")
    order = store.create_order(user["user_id"], "pro_monthly")
    order_id = order["order_id"]

    payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_wh_001",
                    "order_id": order_id,
                }
            }
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    good_sig = hmac.new(b"my_wh_secret", raw, hashlib.sha256).hexdigest()

    # Forged signature must fail with 400
    r_bad = client.post(
        "/billing/webhook/razorpay",
        content=raw,
        headers={"X-Razorpay-Signature": "forged_sig", "Content-Type": "application/json"},
    )
    assert r_bad.status_code == 400

    # Valid webhook settles order & upgrades plan to pro_monthly with 200 credits
    r_good1 = client.post(
        "/billing/webhook/razorpay",
        content=raw,
        headers={"X-Razorpay-Signature": good_sig, "Content-Type": "application/json"},
    )
    assert r_good1.status_code == 200
    assert r_good1.json()["settlement"]["credits"] == 200
    assert r_good1.json()["settlement"]["plan"] == "pro_monthly"

    # Replaying identical webhook MUST be idempotent (still 200 credits, NOT 400!)
    r_good2 = client.post(
        "/billing/webhook/razorpay",
        content=raw,
        headers={"X-Razorpay-Signature": good_sig, "Content-Type": "application/json"},
    )
    assert r_good2.status_code == 200
    assert r_good2.json()["settlement"]["already_settled"] is True
    assert r_good2.json()["settlement"]["credits"] == 200


def test_auto_refund_when_ai_provider_fails(tmp_path, monkeypatch) -> None:
    client, store, profile_id = _setup_client_and_profile(tmp_path, monkeypatch)
    user = store.get_or_create_user("refund@test.dev", "RefundUser")
    ord_info = store.create_order(user["user_id"], "starter_pack")
    store.settle_order_paid(ord_info["order_id"], "pay_init")
    assert store.get_wallet(user["user_id"])["user"]["credits"] == 20

    # Force provider failure (simulates unconfigured / crashed GPU endpoint)
    monkeypatch.setattr(api, "get_ai_provider", lambda: UnconfiguredProvider("gemini_image", "GEMINI_API_KEY"))

    r_fail = client.post(
        "/render/ai-pro",
        data={"user_id": user["user_id"], "profile_id": profile_id, "text": "Should auto-refund"},
    )
    assert r_fail.status_code == 503
    # Wallet MUST still have all 20 credits!
    wallet = store.get_wallet(user["user_id"])
    assert wallet["user"]["credits"] == 20
    reasons = [entry["reason"] for entry in wallet["ledger"]]
    assert any("Refund:" in reason for reason in reasons)
