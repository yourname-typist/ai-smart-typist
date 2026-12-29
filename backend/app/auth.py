"""
Verify Supabase JWT tokens from frontend requests.
Provides:
- get_current_user — verifies JWT via Supabase Auth API
- get_admin_user — verifies user is admin (email in ADMIN_EMAILS)
"""
from fastapi import Header, HTTPException, status, Depends
import httpx
import os


SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")


async def get_current_user(authorization: str = Header(None)):
    """
    Verify the Bearer token by calling Supabase Auth API /auth/v1/user.
    Returns a dict with 'id', 'email', 'user_metadata'.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )

    token = authorization.split(" ", 1)[1].strip()

    url = f"{SUPABASE_URL}/auth/v1/user"
    headers = {
        "Authorization": f"Bearer {token}",
        "apikey": SUPABASE_ANON_KEY,
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not verify token: {str(e)}",
        )

    if resp.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    return resp.json()


async def get_admin_user(user=Depends(get_current_user)):
    """
    Verify current user is an admin (email in ADMIN_EMAILS).
    Returns user dict if admin, else raises 403.
    """
    admin_emails_raw = os.getenv("ADMIN_EMAILS", "")
    admin_emails = [e.strip().lower() for e in admin_emails_raw.split(",") if e.strip()]

    user_email = (user.get("email") or "").lower()
    if not user_email or user_email not in admin_emails:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )

    return user
