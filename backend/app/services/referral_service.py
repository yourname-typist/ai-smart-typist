"""
Referral system helpers — code generation, validation, bonus awarding.
"""
import re
import logging

from app.services.supabase_service import get_supabase

logger = logging.getLogger("uvicorn.error")

REFERRAL_BONUS_PAGES = 10
MAX_REFERRALS_PER_USER = 20


def generate_referral_code(user_id: str, email: str) -> str:
    """Generate a unique referral code based on email + user_id."""
    base = re.sub(r'[^a-zA-Z0-9]', '', (email or 'user').split('@')[0])[:6].upper()
    if not base:
        base = 'USER'
    suffix = user_id.replace('-', '')[:4].upper()
    return f"{base}{suffix}"


def lookup_referrer_by_code(code: str) -> dict:
    """
    Find a user profile by referral_code.
    Returns profile dict or None.
    """
    if not code:
        return None
    try:
        supabase = get_supabase()
        code = code.strip().upper()
        result = (
            supabase.table("profiles")
            .select("id, email, referral_code, referral_count")
            .eq("referral_code", code)
            .single()
            .execute()
        )
        return result.data
    except Exception:
        return None


def record_referral(referrer_id: str, referred_id: str) -> bool:
    """
    Record that referred_id was referred by referrer_id.
    Returns True if successfully recorded.
    """
    try:
        supabase = get_supabase()
        supabase.table("referrals").insert({
            "referrer_id": referrer_id,
            "referred_id": referred_id,
            "bonus_awarded": False,
        }).execute()
        logger.info(f"[REFERRAL] Recorded: {referred_id} referred by {referrer_id}")
        return True
    except Exception as e:
        logger.error(f"[REFERRAL] record failed: {str(e)}")
        return False


def award_referral_bonus(referred_id: str) -> bool:
    """
    Award bonus to both referrer and referred (once per referral).
    Called when referred user processes their first document.
    Returns True if bonus was awarded.
    """
    try:
        supabase = get_supabase()

        # Check if referral exists and not yet awarded
        ref_resp = (
            supabase.table("referrals")
            .select("*")
            .eq("referred_id", referred_id)
            .single()
            .execute()
        )
        ref = ref_resp.data
        if not ref:
            return False

        if ref.get("bonus_awarded"):
            return False

        referrer_id = ref["referrer_id"]

        # Award to both users (lifetime bonus)
        for uid in (referrer_id, referred_id):
            try:
                current = (
                    supabase.table("profiles")
                    .select("bonus_pages_earned, referral_count")
                    .eq("id", uid)
                    .single()
                    .execute()
                ).data
                bonus = int(current.get("bonus_pages_earned") or 0) + REFERRAL_BONUS_PAGES
                update_payload = {"bonus_pages_earned": bonus}
                if uid == referrer_id:
                    rc = int(current.get("referral_count") or 0) + 1
                    update_payload["referral_count"] = rc
                supabase.table("profiles").update(update_payload).eq("id", uid).execute()
            except Exception as e:
                logger.error(f"[REFERRAL] bonus award failed for {uid}: {str(e)}")

        # Mark bonus as awarded
        supabase.table("referrals").update({"bonus_awarded": True}).eq("referred_id", referred_id).execute()
        logger.info(f"[REFERRAL] Bonus awarded: referrer={referrer_id}, referred={referred_id}")
        return True

    except Exception as e:
        logger.error(f"[REFERRAL] award failed: {str(e)}")
        return False
