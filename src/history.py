import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from src.config import DATA_DIR

_HISTORY_LOCK = threading.Lock()
_MAX_HISTORY_PER_USER = 200


def _history_file(data_dir: Path | str | None = None) -> Path:
    base = Path(data_dir or DATA_DIR) / "metadata"
    base.mkdir(parents=True, exist_ok=True)
    return base / "chat_history.json"


def _load_all(data_dir: Path | str | None = None) -> dict:
    path = _history_file(data_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _save_all(data: dict, data_dir: Path | str | None = None) -> None:
    path = _history_file(data_dir)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def append_chat_message(
    username: str,
    question: str,
    response: dict,
    data_dir: Path | str | None = None,
) -> dict:
    """Persist a Q&A turn for the given user so it survives page reloads and restarts."""
    key = (username or "anonymous").strip().lower()
    entry = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "question": question,
        "answer": response.get("answer", ""),
        "intent": response.get("intent", ""),
        "sql": response.get("sql", ""),
        "engine": response.get("engine", ""),
        "cache_status": response.get("cache_status", ""),
        "cache_backend": response.get("cache_backend", ""),
        "timings": response.get("timings", {}),
    }
    with _HISTORY_LOCK:
        all_data = _load_all(data_dir)
        user_list = list(all_data.get(key) or [])
        user_list.insert(0, entry)
        all_data[key] = user_list[:_MAX_HISTORY_PER_USER]
        _save_all(all_data, data_dir)
    return entry


def get_chat_history(username: str, data_dir: Path | str | None = None) -> list[dict]:
    """Return all saved chat history entries (newest first) for the given user."""
    key = (username or "anonymous").strip().lower()
    with _HISTORY_LOCK:
        all_data = _load_all(data_dir)
        return list(all_data.get(key) or [])


def clear_chat_history(username: str, data_dir: Path | str | None = None) -> None:
    """Delete all saved chat history entries for the given user."""
    key = (username or "anonymous").strip().lower()
    with _HISTORY_LOCK:
        all_data = _load_all(data_dir)
        if key in all_data:
            del all_data[key]
            _save_all(all_data, data_dir)

