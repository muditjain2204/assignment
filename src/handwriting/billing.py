"""Zero-cost SQLite credit wallet, order ledger, and Razorpay signature verification.

Runs completely free in Sandbox mode with zero API keys or external database needed.
To enable LIVE Razorpay payments later, set:
    RAZORPAY_KEY_ID=rzp_live_... (or rzp_test_...)
    RAZORPAY_KEY_SECRET=...
    RAZORPAY_WEBHOOK_SECRET=...
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import httpx

BILLING_DB_PATH = Path("data/billing.db")


@dataclass(frozen=True)
class PlanSpec:
    plan_id: str
    name: str
    price_inr: int
    amount_paise: int
    credits: int
    duration_days: int  # 0 = one-time pack, >0 = monthly tier
    badge: str
    description: str

    def to_dict(self) -> dict:
        return {
            "plan_id": self.plan_id,
            "name": self.name,
            "price_inr": self.price_inr,
            "amount_paise": self.amount_paise,
            "credits": self.credits,
            "duration_days": self.duration_days,
            "badge": self.badge,
            "description": self.description,
            "price_per_page_inr": round(self.price_inr / max(self.credits, 1), 2),
        }


# Configurable pricing catalog (adjust freely once you benchmark real GPU cost/page!)
PLANS: Dict[str, PlanSpec] = {
    "starter_pack": PlanSpec(
        plan_id="starter_pack",
        name="Starter Pack",
        price_inr=99,
        amount_paise=9900,
        credits=20,
        duration_days=0,
        badge="Best to try",
        description="20 AI Pro pages — one-time pack, never expires.",
    ),
    "student_pack": PlanSpec(
        plan_id="student_pack",
        name="Student Pack",
        price_inr=199,
        amount_paise=19900,
        credits=60,
        duration_days=0,
        badge="Most popular",
        description="60 AI Pro pages — ideal for a full semester of assignments.",
    ),
    "pro_monthly": PlanSpec(
        plan_id="pro_monthly",
        name="Pro Monthly",
        price_inr=599,
        amount_paise=59900,
        credits=200,
        duration_days=30,
        badge="Best value",
        description="200 AI Pro pages + Pro badge + priority rendering.",
    ),
}


def razorpay_configured() -> bool:
    return bool(os.getenv("RAZORPAY_KEY_ID") and os.getenv("RAZORPAY_KEY_SECRET"))


def verify_razorpay_payment_signature(
    order_id: str,
    payment_id: str,
    signature: str,
    secret: Optional[str] = None,
) -> bool:
    """Verify Razorpay Checkout payment signature using constant-time HMAC-SHA256."""
    key_secret = secret if secret is not None else os.getenv("RAZORPAY_KEY_SECRET", "")
    if not key_secret or not signature:
        return False
    msg = f"{order_id}|{payment_id}".encode("utf-8")
    expected = hmac.new(key_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_razorpay_webhook_signature(
    raw_body: bytes,
    signature_header: str,
    webhook_secret: Optional[str] = None,
) -> bool:
    """Verify Razorpay webhook X-Razorpay-Signature header using constant-time HMAC-SHA256."""
    secret = webhook_secret if webhook_secret is not None else os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    if not secret or not signature_header:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


class BillingStore:
    """Thread-safe SQLite wallet, order tracker, and auditable credit ledger."""

    def __init__(self, db_path: str | Path = BILLING_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    plan TEXT NOT NULL DEFAULT 'free',
                    credits INTEGER NOT NULL DEFAULT 0 CHECK (credits >= 0),
                    plan_expires_at INTEGER,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    amount_paise INTEGER NOT NULL,
                    credits_grant INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'created',
                    provider TEXT NOT NULL DEFAULT 'sandbox',
                    payment_id TEXT,
                    created_at INTEGER NOT NULL,
                    paid_at INTEGER,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                );

                CREATE TABLE IF NOT EXISTS credit_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    delta INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    ref_id TEXT,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                );
                """
            )

    def get_or_create_user(self, email: str, name: str = "Student") -> dict:
        clean_email = email.strip().lower()
        if not clean_email or "@" not in clean_email:
            raise ValueError("Please enter a valid email address.")
        now = int(time.time())
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if row is not None:
                return dict(row)
            user_id = f"usr_{uuid.uuid4().hex[:12]}"
            conn.execute(
                "INSERT INTO users (user_id, email, name, plan, credits, created_at) VALUES (?, ?, ?, 'free', 0, ?)",
                (user_id, clean_email, name.strip() or "Student", now),
            )
            return dict(conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone())

    def get_wallet(self, user_id: str) -> dict:
        with self._connect() as conn:
            user = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if user is None:
                raise KeyError("User not found")
            orders = conn.execute(
                "SELECT order_id, plan_id, amount_paise, credits_grant, status, provider, payment_id, created_at, paid_at "
                "FROM orders WHERE user_id = ? ORDER BY created_at DESC LIMIT 20",
                (user_id,),
            ).fetchall()
            ledger = conn.execute(
                "SELECT id, delta, reason, ref_id, created_at "
                "FROM credit_ledger WHERE user_id = ? ORDER BY id DESC LIMIT 25",
                (user_id,),
            ).fetchall()
            return {
                "user": dict(user),
                "orders": [dict(r) for r in orders],
                "ledger": [dict(r) for r in ledger],
            }

    def create_order(self, user_id: str, plan_id: str) -> dict:
        plan = PLANS.get(plan_id)
        if plan is None:
            raise ValueError(f"Unknown plan_id: {plan_id!r}")

        with self._connect() as conn:
            user = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if user is None:
                raise KeyError("User not found")

        now = int(time.time())
        if razorpay_configured():
            key_id = os.environ["RAZORPAY_KEY_ID"]
            key_secret = os.environ["RAZORPAY_KEY_SECRET"]
            resp = httpx.post(
                "https://api.razorpay.com/v1/orders",
                auth=(key_id, key_secret),
                json={
                    "amount": plan.amount_paise,
                    "currency": "INR",
                    "receipt": f"rcpt_{uuid.uuid4().hex[:12]}",
                    "notes": {"user_id": user_id, "plan_id": plan.plan_id},
                },
                timeout=15.0,
            )
            resp.raise_for_status()
            rzp_order = resp.json()
            order_id = rzp_order["id"]
            provider = "razorpay"
            public_key = key_id
        else:
            order_id = f"sandbox_order_{uuid.uuid4().hex[:12]}"
            provider = "sandbox"
            public_key = None

        with self._connect() as conn:
            conn.execute(
                "INSERT INTO orders (order_id, user_id, plan_id, amount_paise, credits_grant, status, provider, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'created', ?, ?)",
                (order_id, user_id, plan.plan_id, plan.amount_paise, plan.credits, provider, now),
            )

        return {
            "order_id": order_id,
            "user_id": user_id,
            "plan": plan.to_dict(),
            "amount_paise": plan.amount_paise,
            "currency": "INR",
            "provider": provider,
            "razorpay_key_id": public_key,
        }

    def settle_order_paid(self, order_id: str, payment_id: str) -> dict:
        """Idempotently mark an order paid and credit the user's wallet exactly once."""
        now = int(time.time())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            order = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if order is None:
                raise KeyError(f"Order not found: {order_id}")

            # Idempotency guard: never double-grant credits if webhook/verify fires twice!
            if order["status"] == "paid":
                user = conn.execute("SELECT * FROM users WHERE user_id = ?", (order["user_id"],)).fetchone()
                return {
                    "already_settled": True,
                    "order_id": order_id,
                    "credits_granted": 0,
                    "credits": int(user["credits"]),
                    "plan": user["plan"],
                }

            plan = PLANS.get(order["plan_id"])
            credits_grant = int(order["credits_grant"])
            user_id = order["user_id"]

            conn.execute(
                "UPDATE orders SET status = 'paid', payment_id = ?, paid_at = ? WHERE order_id = ?",
                (payment_id, now, order_id),
            )
            if plan and plan.duration_days > 0:
                expires = now + plan.duration_days * 86400
                conn.execute(
                    "UPDATE users SET credits = credits + ?, plan = ?, plan_expires_at = ? WHERE user_id = ?",
                    (credits_grant, plan.plan_id, expires, user_id),
                )
            else:
                conn.execute(
                    "UPDATE users SET credits = credits + ? WHERE user_id = ?",
                    (credits_grant, user_id),
                )

            conn.execute(
                "INSERT INTO credit_ledger (user_id, delta, reason, ref_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, credits_grant, f"Purchased {order['plan_id']} ({order['provider']})", order_id, now),
            )
            user = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return {
                "already_settled": False,
                "order_id": order_id,
                "credits_granted": credits_grant,
                "credits": int(user["credits"]),
                "plan": user["plan"],
            }

    def debit_credits(self, user_id: str, amount: int, reason: str, ref_id: Optional[str] = None) -> int:
        """Atomically deduct credits; raises PermissionError if balance is insufficient."""
        if amount <= 0:
            raise ValueError("Debit amount must be positive")
        now = int(time.time())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            user = conn.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if user is None:
                raise KeyError("User not found")
            cur = conn.execute(
                "UPDATE users SET credits = credits - ? WHERE user_id = ? AND credits >= ?",
                (amount, user_id, amount),
            )
            if cur.rowcount != 1:
                raise PermissionError(f"Insufficient credits (need {amount}, have {int(user['credits'])})")
            conn.execute(
                "INSERT INTO credit_ledger (user_id, delta, reason, ref_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, -amount, reason, ref_id, now),
            )
            updated = conn.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return int(updated["credits"])

    def refund_credits(self, user_id: str, amount: int, reason: str, ref_id: Optional[str] = None) -> int:
        """Refund credits back to a user wallet when a paid generation fails."""
        if amount <= 0:
            return 0
        now = int(time.time())
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE users SET credits = credits + ? WHERE user_id = ?", (amount, user_id))
            conn.execute(
                "INSERT INTO credit_ledger (user_id, delta, reason, ref_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, amount, f"Refund: {reason}", ref_id, now),
            )
            updated = conn.execute("SELECT credits FROM users WHERE user_id = ?", (user_id,)).fetchone()
            return int(updated["credits"])
