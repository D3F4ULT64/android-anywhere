"""Command-line interface for apk-anywhere."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from .backends import BackendError, BACKENDS, RunOptions, get_backend
from .packages import PackageError, validate_input
from .platform_info import detect, describe


def _backend_order() -> list[str]:
    """Return backend preference order for the current host."""
    return ["waydroid", "qemu"] if sys.platform.startswith("linux") else ["qemu", "waydroid"]


def detect_default_backend() -> str:
    """Choose the first ready backend, or the platform's preferred backend."""
    order = _backend_order()
    for name in order:
        if get_backend(name).is_available()[0]:
            return name
    return order[0]


def _find_ready_backend() -> str:
    failures: list[str] = []
    for name in _backend_order():
        ok, reason = get_backend(name).is_available()
        if ok:
            return name
        failures.append(f"{name}: {reason}")
    raise BackendError(
        "No Android backend is ready. Run 'python -m apk_anywhere doctor' for details. "
        f"Detected: {'; '.join(failures)}"
    )


def cmd_doctor(_args: argparse.Namespace) -> int:
    print(f"apk-anywhere {__version__}")
    print(f"Python: {sys.version.split()[0]}")
    print()
    for line in describe(detect()):
        print(line)
    print(f"Default backend: {detect_default_backend()}")
    print(f"Package tools:   {shutil.which('aapt') or shutil.which('aapt2') or 'not found'}")
    print(f"Java:            {shutil.which('java') or 'not found'}")
    print(f"Bundletool:      {os.environ.get('APK_ANYWHERE_BUNDLETOOL') or os.environ.get('APK_ANYWHERE_BUNDLETOOL_JAR') or shutil.which('bundletool') or 'not found'}")
    print()
    for name in BACKENDS:
        ok, reason = get_backend(name).is_available()
        print(f"  {name:<10} {'ready' if ok else 'not ready':<10} {reason}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    try:
        source = validate_input(args.package_file)
        backend_name = args.backend or _find_ready_backend()
        options = RunOptions(
            apk_path=source,
            package=args.package,
            aapt=args.aapt or shutil.which("aapt") or shutil.which("aapt2"),
        )
        get_backend(backend_name).run(options)
    except PackageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BackendError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apk-anywhere",
        description="Install Android apps from APKs, XAPK/APKM/APKS bundles, AABs, or split APK folders.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="Report platform details and backend readiness.")
    doctor.set_defaults(func=cmd_doctor)

    run = subparsers.add_parser("run", help="Install and launch an Android package.")
    run.add_argument("package_file", type=Path, help="APK, XAPK, APKM, APKS, AAB, ZIP or split-APK folder.")
    run.add_argument("--backend", choices=sorted(BACKENDS), help="Force a backend instead of auto-detecting one.")
    run.add_argument("--package", help="Package name to launch if it cannot be detected.")
    run.add_argument("--aapt", help="Path to the aapt or aapt2 binary.")
    run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
