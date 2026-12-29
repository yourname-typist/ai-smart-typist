"""
/api/payments — Razorpay order create + webhook handler.
"""
import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Header
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase
from app.services.razorpay_service import (
    get_key_id,
    create_order,
    verify_payment_signature,
    verify_webhook_signature,
    activate_subscription,
)

logger = logging.getLogger("uvicorn.error")

router = APIRouter()


class CreateOrderRequest(BaseModel):
    plan_code: str  # "pro" | "business"


@router.get("/api/payments/config")
async def payments_config():
    """
    Public config — returns Razorpay Key ID (safe for frontend).
    """
    return {
        "key_id": get_key_id(),
        "currency": "INR",
    }


@router.post("/api/payments/create-order")
async def create_payment_order(
    body: CreateOrderRequest,
    user=Depends(get_current_user),
):
    """
    Create Razorpay order for a plan.
    Returns { order_id, amount, currency, plan_code, key_id }
    """
    user_id = user.get("id")
    user_email = user.get("email", "")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    plan_code = (body.plan_code or "").lower()
    if plan_code not in ("pro", "business"):
        raise HTTPException(status_code=400, detail="Invalid plan code")

    supabase = get_supabase()

    # Fetch plan details
    try:
        plan_resp = (
            supabase.table("plans")
            .select("*")
            .eq("code", plan_code)
            .single()
            .execute()
        )
        plan = plan_resp.data
    except Exception:
        raise HTTPException(status_code=404, detail="Plan not found")

    amount = int(plan.get("price_inr") or 0)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Plan has no price configured")

    # Create Razorpay order
    try:
        order = create_order(
            amount_paise=amount,
            plan_code=plan_code,
            user_id=user_id,
            user_email=user_email,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    # Save order row in payments table
    try:
        supabase.table("payments").insert({
            "user_id": user_id,
            "razorpay_order_id": order["order_id"],
            "plan_code": plan_code,
            "amount_inr": amount,
            "status": "created",
        }).execute()
    except Exception as e:
        logger.error(f"[PAYMENTS] Could not save order row: {str(e)}")

    return {
        "order_id": order["order_id"],
        "amount": amount,
        "currency": "INR",
        "plan_code": plan_code,
        "key_id": get_key_id(),
        "user_email": user_email,
        "user_name": user.get("user_metadata", {}).get("full_name", "") or "",
    }


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str
    plan_code: str


@router.post("/api/payments/verify")
async def verify_payment(
    body: VerifyPaymentRequest,
    user=Depends(get_current_user),
):
    """
    Called from frontend after Razorpay checkout success.
    Verifies signature + activates subscription immediately.
    Webhook will also fire — that's idempotent.
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    # Verify signature
    if not verify_payment_signature(
        body.razorpay_order_id,
        body.razorpay_payment_id,
        body.razorpay_signature,
    ):
        raise HTTPException(status_code=400, detail="Invalid payment signature")

    supabase = get_supabase()

    # Activate subscription
    ok = activate_subscription(
        supabase,
        user_id=user_id,
        plan_code=body.plan_code,
        payment_id=body.razorpay_payment_id,
        order_id=body.razorpay_order_id,
    )

    if not ok:
        raise HTTPException(status_code=500, detail="Subscription activation failed")

    return {"status": "ok", "plan": body.plan_code, "message": "Subscription activated!"}


@router.post("/api/payments/webhook")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str = Header(None),
):
    """
    Razorpay webhook handler — verifies signature + activates subscription.
    This is the PRIMARY source of truth (more reliable than frontend callback).
    """
    body_bytes = await request.body()

    # Verify webhook signature
    if not x_razorpay_signature:
        logger.warning("[WEBHOOK] No signature header")
        raise HTTPException(status_code=400, detail="Missing signature")

    if not verify_webhook_signature(body_bytes, x_razorpay_signature):
        logger.warning("[WEBHOOK] Invalid signature")
        raise HTTPException(status_code=400, detail="Invalid signature")

    try:
        data = json.loads(body_bytes.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {str(e)}")

    event = data.get("event", "")
    payload = data.get("payload", {})

    logger.info(f"[WEBHOOK] Received event: {event}")

    supabase = get_supabase()

    # Handle payment.captured / order.paid
    if event in ("payment.captured", "order.paid"):
        try:
            # Extract data
            if event == "payment.captured":
                payment_entity = payload.get("payment", {}).get("entity", {})
                order_id = payment_entity.get("order_id")
                payment_id = payment_entity.get("id")
                notes = payment_entity.get("notes", {})
                plan_code = notes.get("plan_code", "")
                user_id = notes.get("user_id", "")
            else:  # order.paid
                order_entity = payload.get("order", {}).get("entity", {})
                order_id = order_entity.get("id")
                payment_id = payload.get("payment", {}).get("entity", {}).get("id", "")
                notes = order_entity.get("notes", {})
                plan_code = notes.get("plan_code", "")
                user_id = notes.get("user_id", "")

            if not user_id or not plan_code:
                logger.warning(f"[WEBHOOK] Missing user_id or plan_code in notes")
                return {"status": "ignored", "reason": "missing_notes"}

            # Check if payment already processed
            try:
                existing = (
                    supabase.table("payments")
                    .select("status")
                    .eq("razorpay_order_id", order_id)
                    .single()
                    .execute()
                ).data
                if existing and existing.get("status") == "paid":
                    logger.info(f"[WEBHOOK] Already paid — skipping: {order_id}")
                    return {"status": "already_paid"}
            except Exception:
                pass

            # Activate subscription
            ok = activate_subscription(
                supabase,
                user_id=user_id,
                plan_code=plan_code,
                payment_id=payment_id,
                order_id=order_id,
            )

            if ok:
                logger.info(f"[WEBHOOK] Subscription activated: user={user_id} plan={plan_code}")
                return {"status": "activated"}
            else:
                logger.error(f"[WEBHOOK] Activation failed")
                return {"status": "activation_failed"}

        except Exception as e:
            logger.error(f"[WEBHOOK] Processing error: {str(e)}")
            return {"status": "error", "message": str(e)}

    elif event == "payment.failed":
        try:
            payment_entity = payload.get("payment", {}).get("entity", {})
            order_id = payment_entity.get("order_id")
            if order_id:
                supabase.table("payments").update({
                    "status": "failed",
                }).eq("razorpay_order_id", order_id).execute()
                logger.info(f"[WEBHOOK] Payment failed: {order_id}")
        except Exception as e:
            logger.error(f"[WEBHOOK] Failed event error: {str(e)}")
        return {"status": "recorded_failure"}

    return {"status": "ignored", "event": event}


@router.get("/api/plans")
async def public_list_plans():
    """
    Public endpoint — list active plans (no auth required).
    Used by pricing page to show live prices.
    """
    supabase = get_supabase()
    try:
        result = (
            supabase.table("plans")
            .select("code, name, price_inr, pages_per_month, max_batch_pages, features, is_active")
            .eq("is_active", True)
            .order("price_inr")
            .execute()
        )
        plans = result.data or []
        # Add lifetime flag for free plan
        for p in plans:
            features = p.get("features") or {}
            if isinstance(features, dict):
                p["is_lifetime"] = bool(features.get("lifetime_quota", False))
            else:
                p["is_lifetime"] = (p.get("code") == "free")
        return {"plans": plans}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch plans: {str(e)}")
