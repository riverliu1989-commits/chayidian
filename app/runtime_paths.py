from __future__ import annotations

import os
import sys

from pathlib import Path

from app.version import LEGACY_APP_NAME


def resource_root() -> Path:
    """Read-only application resources in source and packaged builds."""

    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(str(sys._MEIPASS)).resolve()
    return Path(__file__).resolve().parents[1]


def user_data_root() -> Path:
    """Writable per-user storage for archives, drafts and generated packages."""

    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        root = base / LEGACY_APP_NAME
        root.mkdir(parents=True, exist_ok=True)
        return root
    return resource_root()


RESOURCE_ROOT = resource_root()
USER_DATA_ROOT = user_data_root()
