"""Central configuration for the College FAQ Chatbot."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*_args, **_kwargs) -> bool:  # type: ignore[misc]
        return False

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

IS_VERCEL = bool(
    os.getenv("VERCEL")
    or os.getenv("VERCEL_ENV")
    or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
)
SOURCE_FAQS_PATH = BASE_DIR / "data" / "faqs.json"

if IS_VERCEL:
    DATA_DIR = Path("/tmp/college_faq_data")
else:
    DATA_DIR = BASE_DIR / "data"

try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    DATA_DIR = Path("/tmp/college_faq_data")
    DATA_DIR.mkdir(parents=True, exist_ok=True)

FAQS_PATH = DATA_DIR / "faqs.json"
CACHE_NPZ_PATH = DATA_DIR / "embeddings_cache.npz"
CACHE_META_PATH = DATA_DIR / "embeddings_meta.json"
FEEDBACK_PATH = DATA_DIR / "feedback.json"
UNANSWERED_PATH = DATA_DIR / "unanswered.json"

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
STAFF_TELEGRAM_IDS = {
    int(uid.strip())
    for uid in os.getenv("STAFF_TELEGRAM_IDS", "").split(",")
    if uid.strip().isdigit()
}

STAFF_ADMIN_PASSWORD = os.getenv("STAFF_ADMIN_PASSWORD", "admin123")
FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-in-production")

EMBEDDING_MODEL = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.55"))
LOG_UNANSWERED_QUERIES = os.getenv("LOG_UNANSWERED_QUERIES", "true").lower() in {
    "1",
    "true",
    "yes",
    "on",
}

ADMIN_HOST = os.getenv("ADMIN_HOST", "127.0.0.1")
ADMIN_PORT = int(os.getenv("ADMIN_PORT", "5050"))

FALLBACK_MESSAGE = "Sorry, I don't know the answer to that. Please contact the office."
PRIVACY_WARNING = (
    "For your privacy, please do not share personal details such as Aadhaar numbers, "
    "passwords, OTPs, bank details, or phone numbers. "
    "This bot never asks for or stores personal information."
)
