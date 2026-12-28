"""
/api/upload — accept file, validate, store in Supabase, create document row.
"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status
from app.auth import get_current_user
from app.utils.file_validation import validate_upload
from app.services.supabase_service import (
    get_supabase,
    upload_file_to_storage,
)

router = APIRouter()


@router.post("/api/upload")
async def upload_document(
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    """
    Accepts multipart/form-data file.
    Validates MIME + size.
    Uploads to Supabase Storage.
    Creates a `documents` row with status='uploaded'.
    Returns: { document_id, page_count, filename, file_type }
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    # Read + validate
    content = await file.read()
    try:
        meta = validate_upload(content, file.filename or "unknown")
    except HTTPException:
        raise

    # Upload to Supabase Storage
    try:
        storage_path = upload_file_to_storage(content, meta["extension"])
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Storage upload failed: {str(e)}",
        )

    # Insert document row
    supabase = get_supabase()
    try:
        result = (
            supabase.table("documents")
            .insert({
                "user_id": user_id,
                "original_filename": file.filename,
                "file_type": meta["extension"],
                "page_count": 0,            # will be updated in Phase 10
                "status": "uploaded",
                "storage_path": storage_path,
            })
            .execute()
        )
        doc = result.data[0]
    except Exception as e:
        # Clean up uploaded file
        from app.services.supabase_service import delete_file_from_storage
        delete_file_from_storage(storage_path)
        raise HTTPException(
            status_code=500,
            detail=f"DB insert failed: {str(e)}",
        )

    return {
        "document_id": doc["id"],
        "filename": doc["original_filename"],
        "file_type": doc["file_type"],
        "storage_path": storage_path,
    }
