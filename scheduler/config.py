"""
Load environment variables (Lab 5 / Lab 6 style).
Uses project root .env: AZURE_AI_PROJECT_ENDPOINT, AZURE_AI_MODEL_DEPLOYMENT_NAME.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Project root is parent of RRLProject
_this_dir = Path(__file__).resolve().parent
_project_root = _this_dir.parent.parent  # repo root
_env_file = _project_root / ".env"

if _env_file.exists():
    load_dotenv(_env_file)

AZURE_AI_PROJECT_ENDPOINT = os.getenv("AZURE_AI_PROJECT_ENDPOINT", "").strip()
AZURE_AI_MODEL_DEPLOYMENT_NAME = os.getenv("AZURE_AI_MODEL_DEPLOYMENT_NAME", "").strip()


def check_config() -> tuple[bool, list[str]]:
    """Return (ok, list of missing or invalid items)."""
    missing = []
    if not AZURE_AI_PROJECT_ENDPOINT:
        missing.append("AZURE_AI_PROJECT_ENDPOINT")
    if not AZURE_AI_MODEL_DEPLOYMENT_NAME:
        missing.append("AZURE_AI_MODEL_DEPLOYMENT_NAME")
    return (len(missing) == 0, missing)
