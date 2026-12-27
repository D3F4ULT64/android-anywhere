"""Command-line interface for Android Anywhere."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import __version__
from .backends import BackendError, BACKENDS, RunOptions, get_backend
from .packages import PackageError, validate_input
from .phone import cmd_devices, cmd_phone


def _backend_order() -> list[str]:
    """Return backend preference order for the legacy APK installer."""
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
    print(f"android-anywhere {__version__}")
    print(f"Python: {sys.version.split()[0]}")
    missing = []
    for name in ("adb", "scrcpy"):
        path = shutil.which(name)
        print(f"{name:<8} {path or 'not found'}")
        if not path:
            missing.append(name)
    print()
    if "adb" not in missing:
        cmd_devices(_args)
    if missing:
        print("Missing tools. Run 'bash setup.sh' from the project checkout.")
        return 1
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Legacy experimental APK installation command."""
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
        prog="android-anywhere",
        description="Mirror and control a connected Android phone from your computer.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="Check ADB, scrcpy, and connected phones.")
    doctor.set_defaults(func=cmd_doctor)

    devices = subparsers.add_parser("devices", help="List Android devices visible to ADB.")
    devices.set_defaults(func=cmd_devices)

    phone = subparsers.add_parser("phone", help="Open a window to control an Android phone.")
    phone.add_argument("--serial", help="ADB serial of the phone to control.")
    phone.add_argument("--max-size", type=int, metavar="PIXELS", help="Limit the mirrored screen size.")
    phone.add_argument("--no-audio", action="store_true", help="Do not forward phone audio.")
    phone.set_defaults(func=cmd_phone)

    run = subparsers.add_parser(
        "run",
        help="(Legacy) Install and launch an APK using an experimental Android backend.",
    )
    run.add_argument("package_file", type=Path, help="APK, XAPK, APKM, APKS, AAB, ZIP or split-APK folder.")
    run.add_argument("--backend", choices=sorted(BACKENDS), help="Force a legacy backend.")
    run.add_argument("--package", help="Package name to launch if it cannot be detected.")
    run.add_argument("--aapt", help="Path to the aapt or aapt2 binary.")
    run.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
