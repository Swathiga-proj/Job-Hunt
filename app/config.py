"""All settings come from environment variables (see .env.example)."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent.parent
load_dotenv(BASE / ".env", override=False)
DATA = BASE / "data"


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


_db = env("DATABASE_URL", f"sqlite:///{DATA / 'jobs.db'}")
if _db.startswith("postgres://"):
    _db = _db.replace("postgres://", "postgresql+psycopg2://", 1)
elif _db.startswith("postgresql://"):
    _db = _db.replace("postgresql://", "postgresql+psycopg2://", 1)
DATABASE_URL = _db

# --- search ---
LOOKBACK_DAYS = int(env("LOOKBACK_DAYS", "5"))
MIN_SCORE = int(env("MIN_SCORE", "70"))            # 0-100, jobs below this are skipped
MAX_SCORE_PER_RUN = int(env("MAX_SCORE_PER_RUN", "80"))  # caps LLM spend per run

# --- LLM ---
MATCH_MODEL = env("MATCH_MODEL", "gemini-3.1-flash-lite")      # cheap model for scoring / link picking
WRITER_MODEL = env("WRITER_MODEL", "gemini-3.1-flash-lite")   # better model for cover letters

GEMINI_REQUEST_TIMEOUT_SECONDS = max(10.0, float(env("GEMINI_REQUEST_TIMEOUT_SECONDS", "120")))

# Conservative pacing; adjust to the active limits shown in Google AI Studio.
GEMINI_REQUEST_GAP_SECONDS = max(0.0, float(env("GEMINI_REQUEST_GAP_SECONDS", "15")))
GEMINI_MAX_ATTEMPTS = max(1, int(env("GEMINI_MAX_ATTEMPTS", "4")))
GEMINI_RETRY_BASE_SECONDS = max(1.0, float(env("GEMINI_RETRY_BASE_SECONDS", "30")))
GEMINI_RETRY_MAX_SECONDS = max(GEMINI_RETRY_BASE_SECONDS, float(env("GEMINI_RETRY_MAX_SECONDS", "120")))
GEMINI_MAX_SERVER_WAIT_SECONDS = max(0.0, float(env("GEMINI_MAX_SERVER_WAIT_SECONDS", "300")))

# --- review UI ---
REVIEW_USER = env("REVIEW_USER", "swathiga")
REVIEW_PASSWORD = env("REVIEW_PASSWORD")
REVIEW_URL = env("REVIEW_URL")  # set by deploy.sh; linked from the Discord digest

# --- Discord (Server Settings > Integrations > Webhooks > New Webhook > Copy URL) ---
DISCORD_WEBHOOK_URL = env("DISCORD_WEBHOOK_URL")

RESUME_TEXT = (DATA / "resume.md").read_text() if (DATA / "resume.md").exists() else ""
PROFILE = json.loads((DATA / "profile.json").read_text()) if (DATA / "profile.json").exists() else {}

# Local browser helper; upload only the resume explicitly selected by the user.
APPLICATION_RESUME_PATH = env("APPLICATION_RESUME_PATH")
