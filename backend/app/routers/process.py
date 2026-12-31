"""
/api/process — trigger background OCR on an uploaded document.

Phase 20.3: Rate limiting
Phase 20.4: Cleanup endpoint (24h+ old files — admin JWT)
Phase 20.7: Cron cleanup endpoint (24h+ old files — cron secret)
Phase 21: Session upload support (append new pages to existing session)
Phase 17b: Bonus pages in usage check + referral bonus award on first process
"""
import asyncio
import logging
import os
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Header
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase, get_storage_bucket
from app.services.gemini_service import extract_page_from_image
from app.services.pdf_to_images import pdf_to_page_images
from app.services.job_service import create_job, update_job, get_job
from app.utils.rate_limit import check_rate_limit

logger = logging.getLogger("uvicorn.error")

router = APIRouter()

PAGE_DELAY_SECONDS = 14


class ProcessRequest(BaseModel):
    document_id: str
    mode: str = "replica"
    language: str = "auto"


def _is_subscription_expired(expires_iso):
    if not expires_iso:
        return False
    try:
        exp_dt = datetime.fromisoformat(expires_iso.replace("Z", "+00:00"))
        return exp_dt < datetime.now(timezone.utc)
    except Exception:
        return False


def _check_usage_limit(profile: dict, needed_pages: int):
    """
    Check if user has enough quota. Includes bonus_pages_earned in Free plan.
    Raises HTTPException 402 if not.
    Returns effective usage mode: "monthly" or "lifetime".
    """
    plan = (profile.get("plan") or "free").lower()
    expires = profile.get("subscription_expires_at")
    used_monthly = int(profile.get("pages_used_this_month") or 0)
    used_lifetime = int(profile.get("lifetime_free_pages_used") or 0)
    bonus = int(profile.get("bonus_pages_earned") or 0)
    limit = int(profile.get("pages_limit") or 100)

    expired = _is_subscription_expired(expires)

    if plan in ("pro", "business") and not expired:
        remaining = limit - used_monthly
        if needed_pages > remaining:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"{plan.title()} plan limit reached: you have {remaining} "
                    f"pages remaining this month ({used_monthly}/{limit} used). "
                    f"This document needs {needed_pages} pages."
                ),
            )
        return "monthly"
    else:
        free_limit = 100 + bonus
        remaining = free_limit - used_lifetime
        if needed_pages > remaining:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"Free plan limit reached: you have {remaining} "
                    f"pages remaining ({used_lifetime}/{free_limit} used). "
                    f"This document needs {needed_pages} pages. "
                    f"Upgrade to Pro (₹299/month) for 300 pages/month, "
                    f"or refer friends to earn +10 pages per referral."
                ),
            )
        return "lifetime"


@router.post("/api/process")
async def process_document(
    body: ProcessRequest,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
):
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    # ============ RATE LIMIT (Phase 20.3) ============
    check_rate_limit(user_id, max_requests=15, window_seconds=60, endpoint="process")

    supabase = get_supabase()

    try:
        doc_resp = (
            supabase.table("documents")
            .select("*")
            .eq("id", body.document_id)
            .eq("user_id", user_id)
            .single()
            .execute()
        )
        doc = doc_resp.data
    except Exception:
        raise HTTPException(status_code=404, detail="Document not found")

    file_type = (doc.get("file_type") or "").lower()
    if file_type not in ("pdf", "jpg", "jpeg", "png", "images"):
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {file_type}")

    # ============ SESSION UPLOAD DETECTION (Phase 21) ============
    existing_count = 0
    try:
        existing_resp = (
            supabase.table("ocr_pages")
            .select("page_number")
            .eq("document_id", body.document_id)
            .execute()
        )
        existing_count = len(existing_resp.data or [])
    except Exception:
        pass

    logger.info(f"[PROCESS] document={body.document_id} existing_pages={existing_count}")

    bucket = get_storage_bucket()
    pages_data = []

    try:
        if file_type == "pdf":
            storage_path = doc["storage_path"]
            file_bytes = supabase.storage.from_(bucket).download(storage_path)
            page_images = pdf_to_page_images(file_bytes, dpi=150)
            if not page_images:
                raise HTTPException(status_code=400, detail="PDF has no pages")
            for idx, img_bytes in enumerate(page_images, start=1):
                pages_data.append((idx, img_bytes, "image/png"))
            page_count = len(page_images)

        elif file_type == "images":
            storage_paths = doc.get("storage_paths") or []
            if not storage_paths:
                raise HTTPException(status_code=400, detail="No image paths found")

            # Phase 21 — Session upload: process ONLY NEW pages
            if existing_count > 0:
                if existing_count >= len(storage_paths):
                    raise HTTPException(
                        status_code=400,
                        detail="No new pages to process. All pages already processed.",
                    )
                new_paths = storage_paths[existing_count:]
                for i, path in enumerate(new_paths):
                    page_no = existing_count + i + 1
                    img_bytes = supabase.storage.from_(bucket).download(path)
                    pages_data.append((page_no, img_bytes, "image/jpeg"))
                page_count = len(new_paths)
            else:
                # First-time processing — all pages
                for idx, path in enumerate(storage_paths, start=1):
                    img_bytes = supabase.storage.from_(bucket).download(path)
                    pages_data.append((idx, img_bytes, "image/jpeg"))
                page_count = len(storage_paths)

        else:
            # Single image (jpg/jpeg/png)
            storage_path = doc["storage_path"]
            file_bytes = supabase.storage.from_(bucket).download(storage_path)
            mime = "image/jpeg" if file_type in ("jpg", "jpeg") else "image/png"
            pages_data.append((1, file_bytes, mime))
            page_count = 1
    except HTTPException:
        raise
    except Exception as e:
        supabase.table("documents").update({"status": "failed"}).eq("id", body.document_id).execute()
        raise HTTPException(status_code=500, detail=f"Could not process file: {str(e)}")

    # ============ USAGE LIMIT CHECK (with bonus pages) ============
    try:
        profile = (
            supabase.table("profiles")
            .select("plan, pages_used_this_month, pages_limit, subscription_expires_at, lifetime_free_pages_used, bonus_pages_earned")
            .eq("id", user_id)
            .single()
            .execute()
        ).data
    except Exception:
        raise HTTPException(status_code=500, detail="Could not verify usage")

    usage_mode = _check_usage_limit(profile, page_count)

    logger.info(f"[PROCESS] document={body.document_id} new_pages={page_count} total_existing={existing_count} usage_mode={usage_mode}")

    job = create_job(user_id, body.document_id, page_count, body.mode, body.language)
    job_id = job["id"]

    # Update document with total page count (existing + new)
    total_page_count = existing_count + page_count
    try:
        supabase.table("documents").update({
            "status": "processing",
            "page_count": total_page_count,
            "mode": body.mode,
            "language": body.language,
        }).eq("id", body.document_id).execute()
    except Exception:
        pass

    background_tasks.add_task(
        _run_ocr_job,
        job_id,
        body.document_id,
        body.mode,
        body.language,
        pages_data,
        user_id,
        usage_mode,
        existing_count,
    )

    return {
        "job_id": job_id,
        "document_id": body.document_id,
        "status": "queued",
        "pages_total": page_count,
        "existing_pages": existing_count,
        "total_pages": total_page_count,
    }


async def _run_ocr_job(
    job_id: str,
    document_id: str,
    mode: str,
    language: str,
    pages_data: list,
    user_id: str,
    usage_mode: str,
    existing_count: int = 0,
):
    supabase = get_supabase()
    results_count = 0
    failed = []

    # Only delete old pages on FIRST processing (not on session upload)
    if existing_count == 0:
        try:
            supabase.table("ocr_pages").delete().eq("document_id", document_id).execute()
        except Exception:
            pass

    update_job(job_id, status="processing")

    for (page_no, img_bytes, mime) in pages_data:
        try:
            update_job(job_id, current_page=page_no)

            if page_no > 1 and existing_count == 0:
                await asyncio.sleep(PAGE_DELAY_SECONDS)
            elif len(pages_data) > 1 and page_no > (existing_count + 1):
                # Session upload: delay between new pages
                await asyncio.sleep(PAGE_DELAY_SECONDS)

            ocr = await extract_page_from_image(
                image_bytes=img_bytes,
                mime_type=mime,
                language=language,
                page_number=page_no,
            )

            html_content = ocr.get("html", "")
            plain_text = ocr.get("plain_text", "")

            raw_payload = {
                "html": html_content,
                "language": ocr.get("language", language),
                "model_used": ocr.get("_model_used"),
            }

            # Upsert: try delete if exists (in case of retry on same page)
            try:
                supabase.table("ocr_pages").delete().eq("document_id", document_id).eq("page_number", page_no).execute()
            except Exception:
                pass

            supabase.table("ocr_pages").insert({
                "document_id": document_id,
                "page_number": page_no,
                "raw_json": raw_payload,
                "plain_text": plain_text,
                "confidence": 0.9,
                "uncertain_spans": [],
            }).execute()

            results_count += 1
            update_job(job_id, pages_done=results_count)

        except Exception as e:
            logger.error(f"[JOB {job_id}] page {page_no} failed: {str(e)}")
            failed.append({"page": page_no, "error": str(e)})
            try:
                supabase.table("ocr_pages").insert({
                    "document_id": document_id,
                    "page_number": page_no,
                    "raw_json": {"html": "", "error": str(e)},
                    "plain_text": "",
                    "confidence": 0.0,
                    "uncertain_spans": [],
                }).execute()
            except Exception:
                pass

    final_status = "completed" if results_count > 0 else "failed"
    error_msg = None
    if failed:
        error_msg = f"{len(failed)} page(s) failed"

    update_job(job_id, status=final_status, pages_done=results_count, error=error_msg)

    try:
        supabase.table("documents").update({
            "status": final_status,
        }).eq("id", document_id).execute()
    except Exception:
        pass

    # ============ USAGE INCREMENT ============
    try:
        if results_count > 0:
            if usage_mode == "lifetime":
                current = (
                    supabase.table("profiles")
                    .select("lifetime_free_pages_used")
                    .eq("id", user_id)
                    .single()
                    .execute()
                ).data
                cur = int(current.get("lifetime_free_pages_used") or 0)
                supabase.table("profiles").update({
                    "lifetime_free_pages_used": cur + results_count,
                }).eq("id", user_id).execute()
                logger.info(f"[JOB {job_id}] lifetime_free_pages_used += {results_count} → {cur + results_count}")
            else:
                current = (
                    supabase.table("profiles")
                    .select("pages_used_this_month")
                    .eq("id", user_id)
                    .single()
                    .execute()
                ).data
                cur = int(current.get("pages_used_this_month") or 0)
                supabase.table("profiles").update({
                    "pages_used_this_month": cur + results_count,
                }).eq("id", user_id).execute()
                logger.info(f"[JOB {job_id}] pages_used_this_month += {results_count} → {cur + results_count}")
    except Exception as e:
        logger.error(f"[JOB {job_id}] Usage increment failed: {str(e)}")

    # ============ REFERRAL BONUS AWARD (idempotent) ============
    try:
        if results_count > 0:
            from app.services.referral_service import award_referral_bonus
            awarded = award_referral_bonus(user_id)
            if awarded:
                logger.info(f"[JOB {job_id}] Referral bonus awarded (user={user_id})")
    except Exception as e:
        logger.error(f"[JOB {job_id}] Referral bonus award failed: {str(e)}")


@router.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str, user=Depends(get_current_user)):
    user_id = user.get("id")
    job = get_job(job_id)
    if not job or job.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job["id"],
        "document_id": job["document_id"],
        "status": job["status"],
        "pages_total": job["pages_total"],
        "pages_done": job["pages_done"],
        "current_page": job["current_page"],
        "error": job.get("error"),
    }


@router.get("/api/result/{document_id}")
async def get_result(document_id: str, user=Depends(get_current_user)):
    user_id = user.get("id")
    supabase = get_supabase()

    try:
        doc = (
            supabase.table("documents")
            .select("*")
            .eq("id", document_id)
            .eq("user_id", user_id)
            .single()
            .execute()
        ).data
    except Exception:
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        pages_resp = (
            supabase.table("ocr_pages")
            .select("*")
            .eq("document_id", document_id)
            .order("page_number")
            .execute()
        )
        rows = pages_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch results: {str(e)}")

    pages = []
    for row in rows:
        rj = row.get("raw_json") or {}
        pages.append({
            "page_number": row["page_number"],
            "html": rj.get("html", ""),
            "language": rj.get("language"),
            "plain_text": row.get("plain_text", ""),
        })

    return {
        "document_id": document_id,
        "status": doc.get("status"),
        "page_count": doc.get("page_count"),
        "pages": pages,
    }


@router.get("/api/documents")
async def list_documents(user=Depends(get_current_user)):
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()

    try:
        docs_resp = (
            supabase.table("documents")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(10)
            .execute()
        )
        docs = docs_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch documents: {str(e)}")

    result = []
    for doc in docs:
        try:
            pages_resp = (
                supabase.table("ocr_pages")
                .select("*")
                .eq("document_id", doc["id"])
                .order("page_number")
                .execute()
            )
            rows = pages_resp.data or []
        except Exception:
            rows = []

        pages = []
        for row in rows:
            rj = row.get("raw_json") or {}
            pages.append({
                "page_number": row["page_number"],
                "html": rj.get("html", ""),
                "language": rj.get("language"),
                "plain_text": row.get("plain_text", ""),
            })

        result.append({
            "document_id": doc["id"],
            "filename": doc.get("original_filename"),
            "status": doc.get("status"),
            "page_count": doc.get("page_count"),
            "mode": doc.get("mode"),
            "language": doc.get("language"),
            "created_at": doc.get("created_at"),
            "pages": pages,
        })

    return {"documents": result}


@router.delete("/api/documents")
async def delete_all_documents(user=Depends(get_current_user)):
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()
    bucket = get_storage_bucket()

    try:
        docs_resp = (
            supabase.table("documents")
            .select("id, storage_path, storage_paths")
            .eq("user_id", user_id)
            .execute()
        )
        docs = docs_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Fetch failed: {str(e)}")

    paths_to_remove = []
    for d in docs:
        if d.get("storage_path"):
            paths_to_remove.append(d["storage_path"])
        if d.get("storage_paths"):
            paths_to_remove.extend(d["storage_paths"])

    if paths_to_remove:
        try:
            supabase.storage.from_(bucket).remove(paths_to_remove)
        except Exception as e:
            logger.error(f"[RESET] Storage remove failed: {str(e)}")

    try:
        supabase.table("documents").delete().eq("user_id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Delete failed: {str(e)}")

    try:
        supabase.table("jobs").delete().eq("user_id", user_id).execute()
    except Exception:
        pass

    return {"deleted": len(docs), "status": "ok"}


# ============================================================
# Phase 20.4 — Cleanup old files (24h+) — Admin JWT
# ============================================================

@router.post("/api/admin/cleanup-old-files")
async def cleanup_old_files(user=Depends(get_current_user)):
    admin_emails_raw = os.getenv("ADMIN_EMAILS", "")
    admin_emails = [e.strip().lower() for e in admin_emails_raw.split(",") if e.strip()]
    user_email = (user.get("email") or "").lower()
    if not user_email or user_email not in admin_emails:
        raise HTTPException(status_code=403, detail="Admin access required")

    supabase = get_supabase()
    bucket = get_storage_bucket()

    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()

    try:
        old_docs_resp = (
            supabase.table("documents")
            .select("id, storage_path, storage_paths, created_at")
            .lt("created_at", cutoff)
            .execute()
        )
        old_docs = old_docs_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch old documents: {str(e)}")

    if not old_docs:
        return {"deleted_documents": 0, "deleted_files": 0, "status": "nothing_to_clean"}

    files_to_remove = []
    for d in old_docs:
        if d.get("storage_path"):
            files_to_remove.append(d["storage_path"])
        if d.get("storage_paths"):
            files_to_remove.extend(d["storage_paths"])

    deleted_files = 0
    if files_to_remove:
        try:
            supabase.storage.from_(bucket).remove(files_to_remove)
            deleted_files = len(files_to_remove)
        except Exception as e:
            logger.error(f"[CLEANUP] Storage remove failed: {str(e)}")

    doc_ids = [d["id"] for d in old_docs]
    try:
        supabase.table("documents").delete().in_("id", doc_ids).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not delete documents: {str(e)}")

    try:
        supabase.table("jobs").delete().in_("document_id", doc_ids).execute()
    except Exception:
        pass

    logger.info(f"[CLEANUP] Deleted {len(old_docs)} docs + {deleted_files} files")

    return {
        "deleted_documents": len(old_docs),
        "deleted_files": deleted_files,
        "status": "cleaned",
    }


# ============================================================
# Phase 20.7 — Cron-only cleanup endpoint
# ============================================================

@router.post("/api/cron/cleanup-old-files")
async def cron_cleanup_old_files(x_cron_secret: str = Header(None)):
    expected_secret = os.getenv("CRON_SECRET", "")
    if not expected_secret or x_cron_secret != expected_secret:
        raise HTTPException(status_code=403, detail="Invalid cron secret")

    supabase = get_supabase()
    bucket = get_storage_bucket()

    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()

    try:
        old_docs_resp = (
            supabase.table("documents")
            .select("id, storage_path, storage_paths, created_at")
            .lt("created_at", cutoff)
            .execute()
        )
        old_docs = old_docs_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch old documents: {str(e)}")

    if not old_docs:
        return {"deleted_documents": 0, "deleted_files": 0, "status": "nothing_to_clean"}

    files_to_remove = []
    for d in old_docs:
        if d.get("storage_path"):
            files_to_remove.append(d["storage_path"])
        if d.get("storage_paths"):
            files_to_remove.extend(d["storage_paths"])

    deleted_files = 0
    if files_to_remove:
        try:
            supabase.storage.from_(bucket).remove(files_to_remove)
            deleted_files = len(files_to_remove)
        except Exception as e:
            logger.error(f"[CRON CLEANUP] Storage remove failed: {str(e)}")

    doc_ids = [d["id"] for d in old_docs]
    try:
        supabase.table("documents").delete().in_("id", doc_ids).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not delete documents: {str(e)}")

    try:
        supabase.table("jobs").delete().in_("document_id", doc_ids).execute()
    except Exception:
        pass

    logger.info(f"[CRON CLEANUP] Deleted {len(old_docs)} docs + {deleted_files} files")

    return {
        "deleted_documents": len(old_docs),
        "deleted_files": deleted_files,
        "status": "cleaned",
    }
