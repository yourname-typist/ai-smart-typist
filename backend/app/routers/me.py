"""
/api/me — return current user profile, plan, usage stats.
"""
from fastapi import APIRouter, Depends, HTTPException
from app.auth import get_current_user
from app.services.supabase_service import get_supabase

router = APIRouter()


@router.get("/api/me")
async def me(user=Depends(get_current_user)):
    """
    Returns:
      {
        "user": { "id": ..., "email": ..., "full_name": ... },
        "plan": "free" | "pro" | "business",
        "pages_used_this_month": int,
        "pages_limit": int,
        "subscription_expires_at": iso | null
      }
    """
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

    return {
        "user": {
            "id": user.get("id"),
            "email": user.get("email"),
            "full_name": profile.get("full_name") or "",
        },
        "plan": profile.get("plan", "free"),
        "pages_used_this_month": profile.get("pages_used_this_month", 0),
        "pages_limit": profile.get("pages_limit", 20),
        "subscription_expires_at": profile.get("subscription_expires_at"),
    }
