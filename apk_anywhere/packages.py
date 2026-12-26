"""Read and prepare APK files and common third-party APK bundle archives."""

from __future__ import annotations

import json
import re
import shutil
import stat
import tempfile
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Iterator

from . import apk as apk_tools

SUPPORTED_SUFFIXES = {".apk", ".xapk", ".apks", ".apkm", ".aab", ".zip"}
MAX_ARCHIVE_ENTRIES = 4096
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024 * 1024


class PackageError(Exception):
    """Raised when an input is not a supported or usable Android package."""


@dataclass
class PreparedPackage:
    apk_files: list[Path] = field(default_factory=list)
    obb_files: list[tuple[Path, str]] = field(default_factory=list)
    package_name: str | None = None
    bundletool_archive: Path | None = None
    app_bundle: Path | None = None
    workspace: Path | None = None


def validate_input(path: str | Path) -> Path:
    """Validate the selected input's type and basic container structure."""
    source = Path(path).expanduser().resolve()
    if source.is_dir():
        if not any(item.is_file() and item.suffix.lower() == ".apk" for item in source.rglob("*")):
            raise PackageError(f"Directory contains no APK files: {source}")
        return source
    if not source.is_file():
        raise PackageError(f"File not found: {source}")
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        if suffix == ".obb":
            raise PackageError("An .obb file is expansion data, not an installable app. Supply its APK or XAPK bundle too.")
        raise PackageError(
            f"Unsupported file type: {suffix or '(no extension)'}. "
            "Supported: .apk, .xapk, .apks, .apkm, .aab, .zip, or a folder of split APKs."
        )
    if suffix == ".apk":
        try:
            apk_tools.validate(source)
        except apk_tools.ApkError as exc:
            raise PackageError(str(exc)) from exc
    elif not zipfile.is_zipfile(source):
        raise PackageError(f"{suffix} bundle is not a valid ZIP archive: {source.name}")
    elif suffix == ".aab":
        try:
            with zipfile.ZipFile(source) as archive:
                if "BundleConfig.pb" not in archive.namelist():
                    raise PackageError(f"Not a valid Android App Bundle: {source.name}")
        except (OSError, zipfile.BadZipFile) as exc:
            raise PackageError(f"Could not read Android App Bundle: {exc}") from exc
    return source


def _safe_relative_name(name: str) -> PurePosixPath:
    # ZIP names are POSIX-style, but reject backslashes too so a Windows path
    # cannot become traversal when this project is used on Windows.
    normalized = name.replace("\\", "/")
    relative = PurePosixPath(normalized)
    if relative.is_absolute() or not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
        raise PackageError(f"Unsafe path inside package archive: {name!r}")
    if re.match(r"^[A-Za-z]:", relative.parts[0]):
        raise PackageError(f"Unsafe absolute path inside package archive: {name!r}")
    return relative


def _archive_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members = archive.infolist()
    if len(members) > MAX_ARCHIVE_ENTRIES:
        raise PackageError(f"Archive contains too many entries ({len(members)}).")
    total = sum(info.file_size for info in members if not info.is_dir())
    if total > MAX_ARCHIVE_BYTES:
        raise PackageError("Archive expands beyond the 16 GiB safety limit.")
    seen: set[str] = set()
    for info in members:
        if info.is_dir():
            continue
        relative = _safe_relative_name(info.filename)
        identity = relative.as_posix().casefold()
        if identity in seen:
            raise PackageError(f"Archive contains duplicate file paths: {info.filename}")
        seen.add(identity)
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise PackageError(f"Symbolic links are not allowed inside package archives: {info.filename}")
    return members


def _extract_selected_files(
    archive: zipfile.ZipFile,
    workspace: Path,
) -> tuple[list[Path], list[tuple[Path, str]], str | None]:
    members = _archive_members(archive)
    apk_files: list[Path] = []
    obb_files: list[tuple[Path, str]] = []
    hinted_package: str | None = None

    for info in members:
        relative = _safe_relative_name(info.filename)
        suffix = relative.suffix.lower()
        if suffix not in {".apk", ".obb"}:
            continue

        destination = workspace.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Stream the data instead of using ZipFile.extract(), after validating
        # every path component. This also avoids extracting unneeded files.
        with archive.open(info, "r") as src, destination.open("wb") as dst:
            shutil.copyfileobj(src, dst)

        if suffix == ".apk":
            try:
                apk_tools.validate(destination)
            except apk_tools.ApkError as exc:
                raise PackageError(f"Invalid APK in archive ({info.filename}): {exc}") from exc
            apk_files.append(destination)
            continue

        parts = [part for part in relative.parts if part not in (".", "")]
        if len(parts) >= 4 and parts[-4].lower() == "android" and parts[-3].lower() == "obb":
            obb_package = parts[-2]
            obb_relative = "/".join(parts[-2:])
        else:
            match = re.match(r"^(?:main|patch)\.\d+\.([A-Za-z0-9_.]+)\.obb$", relative.name, re.IGNORECASE)
            if not match:
                raise PackageError(
                    f"Cannot determine the package name for OBB file {info.filename!r}; "
                    "place it under Android/obb/<package>/ in the archive."
                )
            obb_package = match.group(1)
            obb_relative = f"{obb_package}/{relative.name}"
        if hinted_package and hinted_package != obb_package:
            raise PackageError("The archive contains OBB files for more than one package.")
        hinted_package = obb_package
        obb_files.append((destination, obb_relative))

    return apk_files, obb_files, hinted_package


def _manifest_package_hint(archive: zipfile.ZipFile) -> str | None:
    """Read an optional XAPK/APKM metadata package name as a fallback to aapt."""
    valid_package = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+$")
    for info in archive.infolist():
        if Path(info.filename).name.lower() not in {"manifest.json", "info.json"}:
            continue
        if info.file_size > 1024 * 1024:
            continue
        try:
            data = json.loads(archive.read(info).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, OSError, RuntimeError):
            continue
        if isinstance(data, dict):
            for key in ("package_name", "packageName", "package"):
                value = data.get(key)
                if isinstance(value, str) and valid_package.fullmatch(value):
                    return value
    return None


def _base_first(apk_files: list[Path], aapt: str | None) -> tuple[list[Path], str | None]:
    if not apk_files:
        return [], None

    infos: list[tuple[Path, apk_tools.ApkMetadata | None]] = [
        (apk_path, apk_tools.read_apk_metadata(apk_path, aapt))
        for apk_path in apk_files
    ]
    package_names = {metadata.package_name for _, metadata in infos if metadata is not None}
    if len(package_names) > 1:
        raise PackageError(
            "The archive contains APKs from different Android packages. "
            "Choose a bundle containing one app only."
        )
    package_name = next(iter(package_names), None)

    if len(apk_files) == 1:
        return apk_files, package_name

    # Only treat an APK as a known base when aapt actually inspected it.
    known_bases = [path for path, metadata in infos if metadata is not None and metadata.split_name is None]
    if len(known_bases) == 1:
        base = known_bases[0]
    elif len(known_bases) > 1:
        raise PackageError("The split bundle contains more than one base APK.")
    else:
        named_bases = [
            path for path in apk_files
            if path.name.lower() in {"base.apk", "base-master.apk", "master.apk", "universal.apk"}
            or path.name.lower().startswith("base-")
        ]
        if not named_bases:
            split_patterns = (
                "split_config.", "config.", "split-", "config_", "split_",
            )
            likely_bases = [
                path for path in apk_files
                if not path.name.lower().startswith(split_patterns)
                and ".config." not in path.name.lower()
                and "_config_" not in path.name.lower()
                and ".split." not in path.name.lower()
            ]
            if len(likely_bases) == 1:
                named_bases = likely_bases
        if len(named_bases) != 1:
            raise PackageError(
                "Could not identify exactly one base APK in this split bundle. "
                "Install aapt/aapt2 so apk-anywhere can inspect split metadata."
            )
        base = named_bases[0]

    ordered = [base] + sorted((path for path in apk_files if path != base), key=lambda p: str(p).lower())
    return ordered, package_name


@contextmanager
def prepare_package(path: str | Path, aapt: str | None = None) -> Iterator[PreparedPackage]:
    """Prepare a single APK, split directory, or XAPK/APKS/APKM/ZIP archive.

    Temporary extraction files live only for the duration of the context.
    APKS files without a universal APK are kept intact for bundletool device
    targeting; installing every variant in such an archive would be incorrect.
    """
    source = validate_input(path)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    prepared = PreparedPackage()

    try:
        if source.is_dir():
            apk_files = [
                item.resolve() for item in source.rglob("*")
                if item.is_file() and item.suffix.lower() == ".apk"
            ]
            obb_root = source / "Android" / "obb"
            if obb_root.exists():
                for obb in obb_root.rglob("*.obb"):
                    relative = obb.relative_to(obb_root).as_posix()
                    prepared.obb_files.append((obb.resolve(), relative))
            prepared.apk_files, prepared.package_name = _base_first(apk_files, aapt)
            obb_packages = {relative.split("/", 1)[0] for _, relative in prepared.obb_files}
            if len(obb_packages) > 1:
                raise PackageError("The selected folder contains OBB data for more than one app.")
            if obb_packages:
                obb_package = next(iter(obb_packages))
                if prepared.package_name and prepared.package_name != obb_package:
                    raise PackageError(
                        f"OBB data is for {obb_package}, but the APK package is {prepared.package_name}."
                    )
                prepared.package_name = prepared.package_name or obb_package
        elif source.suffix.lower() == ".apk":
            prepared.apk_files = [source]
            metadata = apk_tools.read_apk_metadata(source, aapt)
            prepared.package_name = metadata.package_name if metadata else None
        else:
            temporary = tempfile.TemporaryDirectory(prefix="apk-anywhere-")
            workspace = Path(temporary.name)
            prepared.workspace = workspace
            if source.suffix.lower() == ".aab":
                # bundletool builds a signed, device-targetable APK set from an AAB.
                prepared.app_bundle = source
                yield prepared
                return
            with zipfile.ZipFile(source) as archive:
                members = _archive_members(archive)
                manifest_package = _manifest_package_hint(archive)
                universal = [
                    info for info in members
                    if info.filename.replace("\\", "/").lower().endswith("/universal.apk")
                    or info.filename.replace("\\", "/").lower() == "universal.apk"
                ]
                if source.suffix.lower() == ".apks" and not universal:
                    prepared.bundletool_archive = source
                else:
                    prepared.apk_files, prepared.obb_files, obb_package = _extract_selected_files(archive, workspace)
                    if source.suffix.lower() == ".apks" and universal:
                        prepared.apk_files = [
                            apk for apk in prepared.apk_files if apk.name.lower() == "universal.apk"
                        ]
                    prepared.apk_files, prepared.package_name = _base_first(prepared.apk_files, aapt)
                    if manifest_package and prepared.package_name and manifest_package != prepared.package_name:
                        raise PackageError(
                            f"Bundle metadata names {manifest_package}, but the APK package is {prepared.package_name}."
                        )
                    if manifest_package and not prepared.package_name:
                        prepared.package_name = manifest_package
                    if obb_package and prepared.package_name and obb_package != prepared.package_name:
                        raise PackageError(
                            f"OBB data is for {obb_package}, but the APK package is {prepared.package_name}."
                        )
                    if obb_package and not prepared.package_name:
                        prepared.package_name = obb_package

        if not prepared.apk_files and prepared.bundletool_archive is None and prepared.app_bundle is None:
            raise PackageError("No valid APK files were found in the selected input.")
        yield prepared
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise PackageError(f"Could not read Android package {source}: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.cleanup()
