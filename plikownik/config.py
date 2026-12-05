"""Default locations, limits and exclusions."""

import os
import sys
from fnmatch import fnmatchcase
from pathlib import Path

IGNORE_FILE = ".plikownikignore"

# Larger files are indexed by name only.
MAX_CONTENT_BYTES = 20 * 1024 * 1024

EXCLUDED_DIRS = (
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    ".cache", "$recycle.bin", "system volume information",
)

EXCLUDED_FILES = (
    # temporary and lock files
    "~$*", ".~lock.*", "*.swp", "*.swx", "*~", "*.tmp",
    # likely secrets
    ".env", ".env.*", "*.pem", "*.key", "*.kdbx", "id_rsa*", "id_ed25519*",
)


def default_db_path() -> Path:
    if override := os.environ.get("PLIKOWNIK_DB"):
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "plikownik" / "index.db"


def load_ignore_patterns(root: Path) -> list[str]:
    """Read .plikownikignore from a root folder.

    Raises OSError or UnicodeError if the file exists but cannot be read, so
    that a scan never indexes files the user meant to exclude.
    """
    try:
        lines = (root / IGNORE_FILE).read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return []
    return [s for line in lines if (s := line.strip()) and not s.startswith("#")]


def is_excluded(relpath: str, is_dir: bool, patterns: list[str]) -> bool:
    """Case-insensitive match of a "/"-separated path relative to the root.

    A pattern without "/" matches the name, one with "/" matches the whole
    relative path, and a trailing "/" limits it to directories.
    """
    rel = relpath.lower()
    name = rel.rsplit("/", 1)[-1]
    builtin = EXCLUDED_DIRS if is_dir else EXCLUDED_FILES
    if any(fnmatchcase(name, p) for p in builtin):
        return True
    for pattern in patterns:
        pattern = pattern.lower()
        if pattern.endswith("/"):
            if not is_dir:
                continue
            pattern = pattern.rstrip("/")
        target = rel if "/" in pattern else name
        if fnmatchcase(target, pattern.lstrip("/")):
            return True
    return False
