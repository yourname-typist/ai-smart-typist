"""
Razorpay integration — order creation, signature verification, subscription activation.
"""
import os
import hmac
import hashlib
import logging
from datetime import datetime, timedelta, timezone

import razorpay

logger = logging.getLogger("uvicorn.error")

_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")


def get_client():
    """Return Razorpay client."""
    if not _KEY_ID or not _KEY_SECRET:
        raise Exception("Razorpay keys not configured")
    return razorpay.Client(auth=(_KEY_ID, _KEY_SECRET))


def get_key_id() -> str:
    """Return public key ID (safe for frontend)."""
    return _KEY_ID


def create_order(amount_paise: int, plan_code: str, user_id: str, user_email: str) -> dict:
    """
    Create a Razorpay order.
    amount_paise: amount in paise (e.g., 29900 for ₹299)
    Returns dict with order_id, amount, currency.
    """
    client = get_client()

    order_data = {
        "amount": amount_paise,
        "currency": "INR",
        "receipt": f"rcpt_{plan_code}_{user_id[:8]}",
        "notes": {
            "plan_code": plan_code,
            "user_id": user_id,
            "user_email": user_email,
        },
        "payment_capture": 1,
    }

    try:
        order = client.order.create(order_data)
        return {
            "order_id": order["id"],
            "amount": order["amount"],
            "currency": order["currency"],
            "receipt": order.get("receipt", ""),
        }
    except Exception as e:
        logger.error(f"[RAZORPAY] Order create failed: {str(e)}")
        raise Exception(f"Could not create Razorpay order: {str(e)}")


def verify_payment_signature(order_id: str, payment_id: str, signature: str) -> bool:
    """
    Verify payment signature using Razorpay SDK.
    Used on frontend callback (optional — webhook is primary).
    """
    try:
        client = get_client()
        params_dict = {
            "razorpay_order_id": order_id,
            "razorpay_payment_id": payment_id,
            "razorpay_signature": signature,
        }
        client.utility.verify_payment_signature(params_dict)
        return True
    except Exception as e:
        logger.error(f"[RAZORPAY] Signature verify failed: {str(e)}")
        return False


def verify_webhook_signature(body_bytes: bytes, signature: str) -> bool:
    """
    Verify webhook signature (HMAC SHA256).
    body_bytes: raw request body as bytes
    signature: X-Razorpay-Signature header value
    """
    if not _WEBHOOK_SECRET:
        logger.error("[RAZORPAY] Webhook secret not configured")
        return False
    try:
        expected = hmac.new(
            _WEBHOOK_SECRET.encode("utf-8"),
            body_bytes,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)
    except Exception as e:
        logger.error(f"[RAZORPAY] Webhook signature verify failed: {str(e)}")
        return False


def activate_subscription(supabase, user_id: str, plan_code: str, payment_id: str = None, order_id: str = None) -> bool:
    """
    Activate subscription for user based on plan_code.
    - Fetch plan from `plans` table
    - Update profile: plan, pages_limit, subscription_expires_at (30 days)
    - Update payment row status = 'paid'
    Returns True on success.
    """
    try:
        # 1. Fetch plan details
        plan_resp = (
            supabase.table("plans")
            .select("*")
            .eq("code", plan_code)
            .single()
            .execute()
        )
        plan = plan_resp.data
        if not plan:
            logger.error(f"[RAZORPAY] Plan not found: {plan_code}")
            return False

        pages_limit = int(plan.get("pages_per_month") or 0)
        if pages_limit <= 0:
            logger.error(f"[RAZORPAY] Plan has no pages_per_month: {plan_code}")
            return False

        # 2. Calculate expiry (30 days from now)
        expires_at = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()

        # 3. Update profile
        supabase.table("profiles").update({
            "plan": plan_code,
            "pages_limit": pages_limit,
            "pages_used_this_month": 0,   # Fresh month
            "subscription_expires_at": expires_at,
        }).eq("id", user_id).execute()

        logger.info(f"[RAZORPAY] Activated {plan_code} for user {user_id} — {pages_limit} pages/month, expires {expires_at}")

        # 4. Update payment row
        if order_id:
            try:
                supabase.table("payments").update({
                    "razorpay_payment_id": payment_id or "",
                    "status": "paid",
                    "verified_at": datetime.now(timezone.utc).isoformat(),
                }).eq("razorpay_order_id", order_id).execute()
            except Exception as e:
                logger.error(f"[RAZORPAY] Payment row update failed: {str(e)}")

        return True
    except Exception as e:
        logger.error(f"[RAZORPAY] Activation failed: {str(e)}")
        return False
