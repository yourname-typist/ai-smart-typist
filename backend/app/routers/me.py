"""
/api/me — return current user profile, plan, usage stats.
"""
from fastapi import APIRouter, Depends, HTTPException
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
