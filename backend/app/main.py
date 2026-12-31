from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers import me as me_router
from app.routers import upload as upload_router
from app.routers import process as process_router
from app.routers import export as export_router
from app.routers import payments as payments_router
from app.routers import admin as admin_router

settings = get_settings()

app = FastAPI(
    title="AI Smart Typist API",
    description="AI-powered document scanning and DOCX reconstruction backend.",
    version="0.1.0",
)

default_origins = [
    "https://www.needora1.online",
    "https://needora1.online",
    "https://aismarttypist.com",
    "https://www.aismarttypist.com",
    "https://yourname-typist.github.io",
]
env_origins = [
    o.strip().rstrip("/")
    for o in settings.frontend_origins.split(",")
    if o.strip()
]
origins = list(dict.fromkeys(env_origins + default_origins))

# Allows any HTTPS custom domain + local dev without touching Render env vars
default_origin_regex = (
    r"^https://([a-z0-9-]+\.)+[a-z]{2,}$"
    r"|^http://(localhost|127\.0\.0\.1)(:\d+)?$"
)
allow_origin_regex = (
    getattr(settings, "cors_origin_regex", None) or default_origin_regex
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=allow_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============ SECURITY HEADERS (Phase 20.5) ============
@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


app.include_router(me_router.router)
app.include_router(upload_router.router)
app.include_router(process_router.router)
app.include_router(export_router.router)
app.include_router(payments_router.router)
app.include_router(admin_router.router)


@app.get("/api/health")
def health():
    return {"ok": True, "service": "ai-smart-typist", "env": settings.app_env}


@app.get("/")
def root():
    return {"message": "AI Smart Typist API is running", "docs": "/docs"}
