"""
Supabase helpers (service role).
"""
from supabase import create_client, Client
import os


SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
SUPABASE_STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "documents")


def get_supabase() -> Client:
    """Return a Supabase client using the service role key (backend only)."""
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def get_storage_bucket() -> str:
    return SUPABASE_STORAGE_BUCKET
