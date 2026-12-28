"""
/api/upload — accept single file OR multiple images.
Validates, stores in Supabase, creates document row.
"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status
from typing import List

from app.auth import get_current_user
from app.utils.file_validation import validate_upload
from app.services.supabase_service import (
    get_supabase,
    upload_file_to_storage,
    delete_file_from_storage,
)

router = APIRouter()


@router.post("/api/upload")
async def upload_document(
    files: List[UploadFile] = File(...),
    user=Depends(get_current_user),
):
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    if not files or len(files) == 0:
        raise HTTPException(status_code=400, detail="No files provided")

    if len(files) > 100:
        raise HTTPException(status_code=400, detail="Too many files (max 100)")

    # Validate all files
    file_metas = []
    for f in files:
        content = await f.read()
        try:
            meta = validate_upload(content, f.filename or "unknown")
        except HTTPException:
            raise
        file_metas.append({
            "filename": f.filename,
            "content": content,
            "mime": meta["mime"],
            "ext": meta["extension"],
        })

    is_pdf = len(files) == 1 and file_metas[0]["ext"] == "pdf"
    is_single_image = len(files) == 1 and file_metas[0]["ext"] in ("jpg", "jpeg", "png")
    is_multi_images = len(files) > 1 and all(
        m["ext"] in ("jpg", "jpeg", "png") for m in file_metas
    )

    if len(files) > 1 and not is_multi_images:
        raise HTTPException(
            status_code=400,
            detail="Multiple uploads only supported for images. PDFs must be uploaded one at a time.",
        )

    storage_paths = []
    try:
        for m in file_metas:
            path = upload_file_to_storage(m["content"], m["ext"])
            storage_paths.append(path)
    except Exception as e:
        for p in storage_paths:
            delete_file_from_storage(p)
        raise HTTPException(status_code=500, detail=f"Storage upload failed: {str(e)}")

    if is_pdf:
        file_type = "pdf"
        page_count = 0
    elif is_single_image:
        file_type = file_metas[0]["ext"]
        page_count = 1
    else:
        file_type = "images"
        page_count = len(file_metas)

    supabase = get_supabase()
    try:
        insert_payload = {
            "user_id": user_id,
            "original_filename": file_metas[0]["filename"],
            "file_type": file_type,
            "page_count": page_count,
            "status": "uploaded",
            "storage_path": storage_paths[0],
            "storage_paths": storage_paths if len(storage_paths) > 1 else None,
        }
        result = supabase.table("documents").insert(insert_payload).execute()
        doc = result.data[0]
    except Exception as e:
        for p in storage_paths:
            delete_file_from_storage(p)
        raise HTTPException(status_code=500, detail=f"DB insert failed: {str(e)}")

    return {
        "document_id": doc["id"],
        "filename": doc["original_filename"],
        "file_type": doc["file_type"],
        "page_count": page_count,
        "storage_path": storage_paths[0],
        "storage_paths": storage_paths,
    }
