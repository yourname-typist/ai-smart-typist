from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings

settings = get_settings()

app = FastAPI(
    title="AI Smart Typist API",
    description="AI-powered document scanning and DOCX reconstruction backend.",
    version="0.1.0",
)

# CORS — allow frontend origins
origins = [o.strip() for o in settings.frontend_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"ok": True, "service": "ai-smart-typist", "env": settings.app_env}


@app.get("/")
def root():
    return {"message": "AI Smart Typist API is running", "docs": "/docs"}
