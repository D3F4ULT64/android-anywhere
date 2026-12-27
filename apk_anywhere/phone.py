"""Control a physical Android phone through ADB and scrcpy."""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Sequence


class PhoneControlError(RuntimeError):
    """Raised when ADB or scrcpy cannot control a connected phone."""


@dataclass(frozen=True)
class AdbDevice:
    serial: str
    state: str
    details: str = ""


def parse_adb_devices(output: str) -> list[AdbDevice]:
    """Parse the output of adb devices -l."""
    devices: list[AdbDevice] = []

    for line in output.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("list of devices attached"):
            continue

        fields = line.split()
        if len(fields) < 2:
            continue

        serial, state = fields[0], fields[1]
        detail_fields = fields[2:]
        if state == "no" and detail_fields[:1] == ["permissions"]:
            state = "no permissions"
            detail_fields = detail_fields[1:]

        devices.append(AdbDevice(serial, state, " ".join(detail_fields)))

    return devices


def read_devices() -> list[AdbDevice]:
    """Start the ADB server and return its attached-device list."""
    if not shutil.which("adb"):
        raise PhoneControlError(
            "ADB is not installed. Run the project setup script: bash setup.sh"
        )

    try:
        start = subprocess.run(
            ["adb", "start-server"],
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
        if start.returncode:
            message = (start.stderr or start.stdout).strip()
            raise PhoneControlError(message or "Could not start the ADB server.")

        result = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
        )
    except subprocess.TimeoutExpired as exc:
        raise PhoneControlError("ADB timed out while checking connected devices.") from exc
    except OSError as exc:
        raise PhoneControlError(f"Could not execute ADB: {exc}") from exc

    if result.returncode:
        message = (result.stderr or result.stdout).strip()
        raise PhoneControlError(message or "ADB could not list connected devices.")

    return parse_adb_devices(result.stdout)


def _print_devices(devices: Sequence[AdbDevice]) -> None:
    if not devices:
        print("No Android devices detected.")
        return

    print("Android devices:")
    for device in devices:
        suffix = f" — {device.details}" if device.details else ""
        print(f"  {device.serial:<24} {device.state}{suffix}")


def cmd_devices(_args) -> int:
    """List devices visible to ADB."""
    try:
        devices = read_devices()
    except PhoneControlError as exc:
        print(f"android-anywhere: {exc}", file=sys.stderr)
        return 1

    _print_devices(devices)
    if not devices:
        print("Connect your phone with a USB data cable and enable USB debugging.")
    else:
        for device in devices:
            if device.state == "unauthorized":
                print(
                    f"{device.serial}: unlock the phone and approve the "
                    "'Allow USB debugging' prompt."
                )
            elif device.state != "device":
                print(f"{device.serial}: device is not ready (state: {device.state}).")
    return 0


def cmd_phone(args) -> int:
    """Open a scrcpy window for one authorized Android phone."""
    if not shutil.which("scrcpy"):
        print(
            "android-anywhere: scrcpy is not installed. Run: bash setup.sh",
            file=sys.stderr,
        )
        return 1

    try:
        devices = read_devices()
    except PhoneControlError as exc:
        print(f"android-anywhere: {exc}", file=sys.stderr)
        return 1

    online = [device for device in devices if device.state == "device"]

    if args.serial:
        selected = next((device for device in devices if device.serial == args.serial), None)
        if selected is None:
            print(f"android-anywhere: device {args.serial!r} was not found.", file=sys.stderr)
            _print_devices(devices)
            return 2
        if selected.state != "device":
            print(
                f"android-anywhere: device {selected.serial} is {selected.state}. "
                "Unlock the phone and approve the USB debugging prompt.",
                file=sys.stderr,
            )
            return 2
    else:
        if not online:
            _print_devices(devices)
            print(
                "Unlock your Android phone, enable Developer options → USB debugging, "
                "connect it with a data-capable USB cable, and approve the computer "
                "on the phone. Then run this command again.",
                file=sys.stderr,
            )
            return 2

        if len(online) > 1:
            print(
                "More than one Android device is connected. Choose one with "
                "'android-anywhere phone --serial SERIAL':",
                file=sys.stderr,
            )
            _print_devices(online)
            return 2

        selected = online[0]

    command = ["scrcpy", "--serial", selected.serial]
    if args.max_size:
        if args.max_size < 100:
            print("android-anywhere: --max-size must be at least 100 pixels.", file=sys.stderr)
            return 2
        command.extend(["--max-size", str(args.max_size)])
    if args.no_audio:
        command.append("--no-audio")

    print(f"Opening {selected.serial} with scrcpy. Close its window to disconnect.")
    try:
        return subprocess.run(command, check=False).returncode
    except OSError as exc:
        print(f"android-anywhere: could not start scrcpy: {exc}", file=sys.stderr)
        return 1
