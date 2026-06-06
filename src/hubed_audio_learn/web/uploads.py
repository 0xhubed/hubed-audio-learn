"""Validation and saving for uploaded documents and referenced URLs."""
from __future__ import annotations

import os
from pathlib import Path

ALLOWED_EXTS = {".pdf", ".md", ".txt", ".rst"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB per file
MAX_FILES = 10


class UploadError(Exception):
    """Raised when an upload fails validation."""


def sanitize_filename(name: str) -> str:
    """Strip any directory components, keeping just the base name."""
    return os.path.basename(name.replace("\\", "/")).strip()


def split_urls(raw: str) -> tuple[list[str], list[str]]:
    """Split comma- or newline-separated text into (valid, invalid) URL lists."""
    valid: list[str] = []
    invalid: list[str] = []
    for line in raw.replace(",", "\n").splitlines():
        token = line.strip()
        if not token:
            continue
        if token.startswith(("http://", "https://")):
            valid.append(token)
        else:
            invalid.append(token)
    return valid, invalid


def save_upload(*, filename: str, data: bytes, dest_dir: Path) -> str:
    """Validate and write one upload. Returns the saved absolute path as a str.

    Raises UploadError on a disallowed extension or oversize file.
    """
    safe = sanitize_filename(filename)
    if not safe:
        raise UploadError("empty filename")
    if Path(safe).suffix.lower() not in ALLOWED_EXTS:
        raise UploadError(
            f"unsupported file type {Path(safe).suffix!r}; "
            f"allowed: {', '.join(sorted(ALLOWED_EXTS))}")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError(
            f"{safe} is too large ({len(data)} bytes; max {MAX_UPLOAD_BYTES})")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / safe
    out.write_bytes(data)
    return str(out)
