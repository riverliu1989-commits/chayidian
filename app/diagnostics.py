from __future__ import annotations

import json
import platform
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from app.runtime_paths import USER_DATA_ROOT
from app.version import APP_VERSION_LABEL


def _redact_user_home(text: str) -> str:
    try:
        home = str(Path.home().resolve())
    except OSError:
        return text
    if not home or len(home) < 4:
        return text
    return text.replace(home, "%USERPROFILE%").replace(home.replace("\\", "/"), "%USERPROFILE%")


def write_failure_diagnostic(
    error: BaseException,
    *,
    operation: str,
    case: dict[str, Any] | None = None,
) -> Path:
    """Write actionable support evidence without copying ticket contents."""

    timestamp = datetime.now().astimezone()
    source_files: list[dict[str, object]] = []
    for record in (case or {}).get("source_files", []):
        path = Path(str(record.get("archived_path", "")))
        source_files.append(
            {
                "name": str(record.get("original_name", path.name)),
                "category": str(record.get("category", "")),
                "suffix": path.suffix.lower(),
                "exists": path.is_file(),
                "size": path.stat().st_size if path.is_file() else None,
            }
        )
    raw_trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    payload = {
        "application_version": APP_VERSION_LABEL,
        "time": timestamp.isoformat(timespec="seconds"),
        "operation": operation,
        "case_id": str((case or {}).get("case_id", "")),
        "system": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "architecture": platform.machine(),
        },
        "error_type": type(error).__name__,
        "error_message": _redact_user_home(str(error)),
        "traceback": _redact_user_home(raw_trace),
        "source_files": source_files,
    }
    directory = USER_DATA_ROOT / "diagnostics"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{timestamp.strftime('%Y%m%d_%H%M%S_%f')}_{operation}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
