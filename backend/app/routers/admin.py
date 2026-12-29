"""
/api/admin — admin-only endpoints for managing plans, users, and system.

All endpoints require ADMIN_EMAILS match.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from datetime import datetime, timezone

from app.auth import get_admin_user
from app.services.supabase_service import get_supabase

router = APIRouter()


# ============================================================
# PLANS — View + Edit
# ============================================================

@router.get("/api/admin/plans")
async def admin_list_plans(admin=Depends(get_admin_user)):
    """List all plans (including inactive)."""
    supabase = get_supabase()
    try:
        result = supabase.table("plans").select("*").order("price_inr").execute()
        return {"plans": result.data or []}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class PlanUpdateRequest(BaseModel):
    price_inr: int | None = None
    pages_per_month: int | None = None
    max_batch_pages: int | None = None
    name: str | None = None
    features: dict | None = None
    is_active: bool | None = None


@router.patch("/api/admin/plans/{code}")
async def admin_update_plan(
    code: str,
    body: PlanUpdateRequest,
    admin=Depends(get_admin_user),
):
    """Update a plan's details."""
    supabase = get_supabase()

    update_data = {}
    if body.price_inr is not None:
        update_data["price_inr"] = body.price_inr
    if body.pages_per_month is not None:
        update_data["pages_per_month"] = body.pages_per_month
    if body.max_batch_pages is not None:
        update_data["max_batch_pages"] = body.max_batch_pages
    if body.name is not None:
        update_data["name"] = body.name
    if body.features is not None:
        update_data["features"] = body.features
    if body.is_active is not None:
        update_data["is_active"] = body.is_active

    if not update_data:
        raise HTTPException(status_code=400, detail="No fields to update")

    try:
        result = supabase.table("plans").update(update_data).eq("code", code).execute()
        if not result.data:
            raise HTTPException(status_code=404, detail="Plan not found")
        return {"plan": result.data[0], "status": "updated"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# USERS — List, View, Override plan, Reset usage
# ============================================================

@router.get("/api/admin/users")
async def admin_list_users(admin=Depends(get_admin_user)):
    """List all users with plan + usage stats."""
    supabase = get_supabase()
    try:
        result = (
            supabase.table("profiles")
            .select("id, email, full_name, plan, pages_used_this_month, lifetime_free_pages_used, pages_limit, bonus_pages_earned, referral_count, subscription_expires_at, created_at")
            .order("created_at", desc=True)
            .limit(200)
            .execute()
        )
        return {"users": result.data or [], "total": len(result.data or [])}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class UserPlanOverrideRequest(BaseModel):
    plan: str  # "free" | "pro" | "business"
    expires_at: str | None = None  # ISO timestamp


@router.patch("/api/admin/users/{user_id}/plan")
async def admin_override_user_plan(
    user_id: str,
    body: UserPlanOverrideRequest,
    admin=Depends(get_admin_user),
):
    """Manually override a user's plan (no payment needed)."""
    plan = (body.plan or "").lower()
    if plan not in ("free", "pro", "business"):
        raise HTTPException(status_code=400, detail="Invalid plan")

    supabase = get_supabase()

    # Fetch plan details
    try:
        plan_resp = supabase.table("plans").select("*").eq("code", plan).single().execute()
        plan_data = plan_resp.data
    except Exception:
        raise HTTPException(status_code=404, detail="Plan not found")

    pages_limit = int(plan_data.get("pages_per_month") or 100)

    update_data = {
        "plan": plan,
        "pages_limit": pages_limit,
    }

    if plan == "free":
        update_data["subscription_expires_at"] = None
    elif body.expires_at:
        update_data["subscription_expires_at"] = body.expires_at
    else:
        # Default 30 days from now
        from datetime import timedelta
        update_data["subscription_expires_at"] = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()

    try:
        result = supabase.table("profiles").update(update_data).eq("id", user_id).execute()
        if not result.data:
            raise HTTPException(status_code=404, detail="User not found")
        return {"user": result.data[0], "status": "updated"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class UsageResetRequest(BaseModel):
    reset_type: str  # "monthly" | "lifetime" | "both"


@router.patch("/api/admin/users/{user_id}/reset-usage")
async def admin_reset_user_usage(
    user_id: str,
    body: UsageResetRequest,
    admin=Depends(get_admin_user),
):
    """Reset a user's usage counters."""
    supabase = get_supabase()

    update_data = {}
    if body.reset_type in ("monthly", "both"):
        update_data["pages_used_this_month"] = 0
    if body.reset_type in ("lifetime", "both"):
        update_data["lifetime_free_pages_used"] = 0

    if not update_data:
        raise HTTPException(status_code=400, detail="Invalid reset_type")

    try:
        result = supabase.table("profiles").update(update_data).eq("id", user_id).execute()
        if not result.data:
            raise HTTPException(status_code=404, detail="User not found")
        return {"user": result.data[0], "status": "reset"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# GLOBAL USAGE RESET (all users — monthly reset)
# ============================================================

@router.post("/api/admin/reset-monthly-all")
async def admin_reset_monthly_all(admin=Depends(get_admin_user)):
    """
    Reset pages_used_this_month for ALL users.
    Should be run once per month (manually or via cron).
    """
    supabase = get_supabase()
    try:
        result = (
            supabase.table("profiles")
            .update({"pages_used_this_month": 0})
            .neq("id", "00000000-0000-0000-0000-000000000000")  # trick to update all
            .execute()
        )
        return {"reset_count": len(result.data or []), "status": "ok"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# PAYMENTS — History
# ============================================================

@router.get("/api/admin/payments")
async def admin_list_payments(admin=Depends(get_admin_user)):
    """List recent payments."""
    supabase = get_supabase()
    try:
        result = (
            supabase.table("payments")
            .select("*")
            .order("created_at", desc=True)
            .limit(100)
            .execute()
        )
        return {"payments": result.data or [], "total": len(result.data or [])}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# STATS — Dashboard summary
# ============================================================

@router.get("/api/admin/stats")
async def admin_stats(admin=Depends(get_admin_user)):
    """Get overall platform statistics."""
    supabase = get_supabase()
    try:
        # Total users
        users_resp = supabase.table("profiles").select("id, plan", count="exact").execute()
        total_users = users_resp.count or len(users_resp.data or [])

        # Users by plan
        plan_counts = {"free": 0, "pro": 0, "business": 0}
        for u in (users_resp.data or []):
            p = (u.get("plan") or "free").lower()
            if p in plan_counts:
                plan_counts[p] += 1

        # Payments (paid)
        payments_resp = supabase.table("payments").select("amount_inr, status").execute()
        paid_payments = [p for p in (payments_resp.data or []) if p.get("status") == "paid"]
        total_revenue_paise = sum(int(p.get("amount_inr") or 0) for p in paid_payments)

        # Total documents
        docs_resp = supabase.table("documents").select("id", count="exact").execute()
        total_docs = docs_resp.count or len(docs_resp.data or [])

        # Total ocr_pages
        pages_resp = supabase.table("ocr_pages").select("id", count="exact").execute()
        total_pages = pages_resp.count or len(pages_resp.data or [])

        return {
            "total_users": total_users,
            "users_by_plan": plan_counts,
            "total_revenue_inr": total_revenue_paise / 100,
            "total_paid_payments": len(paid_payments),
            "total_documents": total_docs,
            "total_pages_processed": total_pages,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
