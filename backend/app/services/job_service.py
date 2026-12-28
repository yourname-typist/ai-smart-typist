"""
Job queue helper — creates and updates OCR jobs.
"""
import logging
from datetime import datetime, timezone

from app.services.supabase_service import get_supabase

logger = logging.getLogger("uvicorn.error")


def create_job(user_id: str, document_id: str, pages_total: int, mode: str, language: str) -> dict:
    """Create a job row and return it."""
    supabase = get_supabase()
    result = (
        supabase.table("jobs")
        .insert({
            "user_id": user_id,
            "document_id": document_id,
            "status": "queued",
            "pages_total": pages_total,
            "pages_done": 0,
            "current_page": 0,
            "mode": mode,
            "language": language,
        })
        .execute()
    )
    return result.data[0]


def update_job(job_id: str, **fields) -> dict:
    """Update a job row with any fields."""
    supabase = get_supabase()
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    try:
        result = (
            supabase.table("jobs")
            .update(fields)
            .eq("id", job_id)
            .execute()
        )
        return result.data[0] if result.data else {}
    except Exception as e:
        logger.error(f"[JOB] update failed: {str(e)}")
        return {}


def get_job(job_id: str) -> dict:
    """Fetch job row."""
    supabase = get_supabase()
    try:
        result = supabase.table("jobs").select("*").eq("id", job_id).single().execute()
        return result.data
    except Exception:
        return {}
