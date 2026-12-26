"""Validate APK files and read basic metadata from them."""

from __future__ import annotations

import re
import subprocess
import zipfile
from pathlib import Path


class ApkError(Exception):
    """Raised when a file is not a usable APK."""


def validate(path: str | Path) -> Path:
    """Check that the file exists and looks like an APK. Return its resolved path."""
    apk = Path(path).expanduser().resolve()
    if not apk.is_file():
        raise ApkError(f"File not found: {apk}")
    if apk.suffix.lower() != ".apk":
        raise ApkError(f"Expected a .apk file, got: {apk.name}")
    if not zipfile.is_zipfile(apk):
        raise ApkError(f"Not a valid APK (not a ZIP archive): {apk.name}")
    try:
        with zipfile.ZipFile(apk) as archive:
            if "AndroidManifest.xml" not in archive.namelist():
                raise ApkError(f"Not a valid APK (no AndroidManifest.xml): {apk.name}")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ApkError(f"Could not read APK: {apk.name}: {exc}") from exc
    return apk


_PACKAGE_RE = re.compile(r"package: name='([^']+)'")


def read_package_name(path: str | Path, aapt: str | None) -> str | None:
    """Return the package name using aapt, or None if it is unavailable or fails."""
    if not aapt:
        return None
    try:
        result = subprocess.run(
            [aapt, "dump", "badging", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _PACKAGE_RE.search(result.stdout)
    return match.group(1) if match else None
