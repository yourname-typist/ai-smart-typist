"""
/api/me — return current user profile, plan, usage stats.
/api/referral/apply — apply a referral code.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase

router = APIRouter()


@router.get("/api/me")
async def me(user=Depends(get_current_user)):
    supabase = get_supabase()
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    try:
        result = (
            supabase.table("profiles")
            .select("*")
            .eq("id", user_id)
            .single()
            .execute()
        )
        profile = result.data
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Profile not found: {str(e)}")

    plan = (profile.get("plan") or "free").lower()
    expires = profile.get("subscription_expires_at")
    used_monthly = int(profile.get("pages_used_this_month") or 0)
    used_lifetime = int(profile.get("lifetime_free_pages_used") or 0)
    limit = int(profile.get("pages_limit") or 100)

    return {
        "user": {
            "id": user.get("id"),
            "email": user.get("email"),
            "full_name": profile.get("full_name") or "",
        },
        "plan": plan,
        "pages_used_this_month": used_monthly,
        "lifetime_free_pages_used": used_lifetime,
        "bonus_pages_earned": int(profile.get("bonus_pages_earned") or 0),
        "pages_limit": limit,
        "subscription_expires_at": expires,
        "referral_code": profile.get("referral_code") or "",
        "referral_count": int(profile.get("referral_count") or 0),
    }


class ReferralApplyRequest(BaseModel):
    referral_code: str


@router.post("/api/referral/apply")
async def apply_referral(
    body: ReferralApplyRequest,
    user=Depends(get_current_user),
):
    """
    Apply a referral code to the current user's account.
    Called once after signup.
    """
    from app.services.referral_service import (
        lookup_referrer_by_code,
        record_referral,
        MAX_REFERRALS_PER_USER,
    )

    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    code = (body.referral_code or "").strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Referral code required")

    supabase = get_supabase()

    # Check user hasn't already been referred
    try:
        profile = (
            supabase.table("profiles")
            .select("referred_by")
            .eq("id", user_id)
            .single()
            .execute()
        ).data
        if profile and profile.get("referred_by"):
            raise HTTPException(status_code=400, detail="Referral already applied")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=404, detail="Profile not found")

    # Lookup referrer by code
    referrer = lookup_referrer_by_code(code)
    if not referrer:
        raise HTTPException(status_code=404, detail="Invalid referral code")

    if referrer["id"] == user_id:
        raise HTTPException(status_code=400, detail="You cannot refer yourself")

    # Check referrer hasn't exceeded max referrals
    referrer_count = int(referrer.get("referral_count") or 0)
    if referrer_count >= MAX_REFERRALS_PER_USER:
        raise HTTPException(status_code=400, detail="Referrer has reached maximum referrals")

    # Record referral
    ok = record_referral(referrer["id"], user_id)
    if not ok:
        raise HTTPException(status_code=500, detail="Could not record referral")

    # Update profile with referred_by
    try:
        supabase.table("profiles").update({
            "referred_by": referrer["id"],
        }).eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not save referral: {str(e)}")

    return {
        "status": "ok",
        "referrer": referrer.get("email"),
        "bonus_on_first_process": 10,
    }
