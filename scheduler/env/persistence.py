"""
Persistence utility for RRL-Scheduler.
Saves and loads dataclasses/state to JSON files in the data directory.
"""
import json
import logging
import shutil
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Type, TypeVar, Optional

logger = logging.getLogger(__name__)

T = TypeVar("T")

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

def ensure_data_dir():
    """Ensure the data directory exists."""
    if not DATA_DIR.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)

def save_json(filename: str, data: Any):
    """Save data to a JSON file in the data directory."""
    ensure_data_dir()
    path = DATA_DIR / filename
    
    # Create backup if exists
    if path.exists():
        backup = path.with_suffix(".json.bak")
        shutil.copy(path, backup)
        
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, default=str)
    except Exception as e:
        logger.error(f"Failed to save {filename}: {e}")
        # Restore backup if save failed
        if path.exists() and path.with_suffix(".json.bak").exists():
            shutil.copy(path.with_suffix(".json.bak"), path)
        raise

def load_json(filename: str, default: Any = None) -> Any:
    """Load data from a JSON file in the data directory."""
    path = DATA_DIR / filename
    if not path.exists():
        return default if default is not None else {}
    
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Failed to load {filename}: {e}")
        return default if default is not None else {}

def save_dataclass(filename: str, obj: Any):
    """Save a dataclass or list of dataclasses to JSON."""
    if isinstance(obj, list):
        data = [asdict(i) if is_dataclass(i) else i for i in obj]
    elif is_dataclass(obj):
        data = asdict(obj)
    else:
        data = obj
    save_json(filename, data)
