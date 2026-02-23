"""
Load environment variables for Azure OpenAI connectivity.
Uses project root .env with AZURE_OPENAI_* variables.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Project root is parent of scheduler
_this_dir = Path(__file__).resolve().parent
_project_root = _this_dir.parent  # RRLProject root
_env_file = _project_root / ".env"

if _env_file.exists():
    load_dotenv(_env_file)

# ---- Primary Azure OpenAI settings ----
AZURE_OPENAI_ENDPOINT = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip()
AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY", "").strip()
AZURE_OPENAI_CHAT_DEPLOYMENT_NAME = os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME", "").strip()
AZURE_OPENAI_API_VERSION = os.getenv("AZURE_OPENAI_API_VERSION", "2025-01-01-preview").strip()

# ---- Legacy aliases (fallbacks) ----
AZURE_AI_PROJECT_ENDPOINT = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
AZURE_AI_MODEL_DEPLOYMENT_NAME = os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()

# ---- Geoapify Location API ----
GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY", "").strip()


def check_config() -> tuple[bool, list[str]]:
    """Return (ok, list of missing or invalid items)."""
    missing = []
    endpoint = AZURE_OPENAI_ENDPOINT or AZURE_AI_PROJECT_ENDPOINT
    api_key = AZURE_OPENAI_API_KEY
    deployment = AZURE_OPENAI_CHAT_DEPLOYMENT_NAME or AZURE_AI_MODEL_DEPLOYMENT_NAME

    if not endpoint:
        missing.append("AZURE_OPENAI_ENDPOINT")
    if not api_key:
        missing.append("AZURE_OPENAI_API_KEY")
    if not deployment:
        missing.append("AZURE_OPENAI_CHAT_DEPLOYMENT_NAME")
    return (len(missing) == 0, missing)
