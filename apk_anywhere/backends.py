"""Backends that install and launch APKs: Waydroid on Linux, QEMU elsewhere."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import apk as apk_tools

ADB_PORT = 5555
DEFAULT_RAM_MB = 4096
BOOT_TIMEOUT_S = 300
ADB_POLL_TIMEOUT_S = 15


class BackendError(Exception):
    """Raised when a backend cannot install or launch an APK."""


@dataclass
class RunOptions:
    apk_path: Path
    package: str | None = None
    aapt: str | None = None


class Backend:
    name = "base"

    def is_available(self) -> tuple[bool, str]:
        raise NotImplementedError

    def run(self, options: RunOptions) -> None:
        raise NotImplementedError


class WaydroidBackend(Backend):
    """Run Android apps in Waydroid. Requires Linux and Android binder support."""

    name = "waydroid"

    def is_available(self) -> tuple[bool, str]:
        if platform.system() != "Linux":
            return False, "Waydroid is only supported on Linux"
        if shutil.which("waydroid") is None:
            return False, "waydroid is not installed (see scripts/install_waydroid_debian.sh)"
        binder_paths = ("/dev/binder", "/dev/binderfs/binder", "/dev/anbox-binder")
        if not any(Path(path).exists() for path in binder_paths):
            return False, "binder support not found (/dev/binder or binderfs device missing)"
        return True, "Waydroid and binder device found"

    def _waydroid(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["waydroid", *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise BackendError(f"waydroid {' '.join(args)} timed out") from exc
        except OSError as exc:
            raise BackendError(f"Could not run waydroid: {exc}") from exc

    def _ensure_session(self) -> None:
        status = self._waydroid("status", timeout=30)
        if status.returncode == 0 and "RUNNING" in status.stdout.upper():
            return
        try:
            subprocess.Popen(
                ["waydroid", "session", "start"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_detached_process_kwargs(),
            )
        except OSError as exc:
            raise BackendError(f"Could not start Waydroid session: {exc}") from exc

        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while time.monotonic() < deadline:
            time.sleep(3)
            status = self._waydroid("status", timeout=30)
            if status.returncode == 0 and "RUNNING" in status.stdout.upper():
                return
        raise BackendError("Waydroid session did not start within 5 minutes")

    def run(self, options: RunOptions) -> None:
        ok, reason = self.is_available()
        if not ok:
            raise BackendError(reason)

        self._ensure_session()
        install = self._waydroid("app", "install", str(options.apk_path), timeout=600)
        if install.returncode != 0:
            details = install.stderr.strip() or install.stdout.strip() or "no error output"
            raise BackendError(f"Waydroid install failed: {details}")

        package = options.package or apk_tools.read_package_name(options.apk_path, options.aapt)
        if package is None:
            print("Installed. Could not determine the package name; use --package to launch it.")
            return

        launch = self._waydroid("app", "launch", package, timeout=60)
        if launch.returncode != 0:
            details = launch.stderr.strip() or launch.stdout.strip() or "no error output"
            raise BackendError(f"Waydroid launch failed: {details}")
        print(f"Launched {package} in Waydroid.")


class QemuBackend(Backend):
    """Run an Android-x86 image in QEMU and install the APK over adb.

    Set APK_ANYWHERE_IMAGE to the image path and optionally set
    APK_ANYWHERE_RAM_MB (default 4096) or APK_ANYWHERE_IMAGE_FORMAT (raw/qcow2).
    """

    name = "qemu"

    def image_path(self) -> Path | None:
        value = os.environ.get("APK_ANYWHERE_IMAGE")
        return Path(value).expanduser() if value else None

    def ram_mb(self) -> int:
        raw = os.environ.get("APK_ANYWHERE_RAM_MB", str(DEFAULT_RAM_MB))
        try:
            ram = int(raw)
        except ValueError as exc:
            raise BackendError(f"APK_ANYWHERE_RAM_MB must be an integer, got: {raw!r}") from exc
        if ram < 1024:
            raise BackendError("APK_ANYWHERE_RAM_MB must be at least 1024")
        return ram

    def image_format(self, image: Path) -> str:
        configured = os.environ.get("APK_ANYWHERE_IMAGE_FORMAT")
        if configured:
            value = configured.lower()
            if value not in {"raw", "qcow2"}:
                raise BackendError("APK_ANYWHERE_IMAGE_FORMAT must be 'raw' or 'qcow2'")
            return value
        return "qcow2" if image.suffix.lower() in {".qcow2", ".qcow"} else "raw"

    def is_available(self) -> tuple[bool, str]:
        missing = [tool for tool in ("qemu-system-x86_64", "adb") if shutil.which(tool) is None]
        if missing:
            return False, f"missing tools: {', '.join(missing)}"
        image = self.image_path()
        if image is None:
            return False, "APK_ANYWHERE_IMAGE is not set"
        if not image.is_file():
            return False, f"disk image not found: {image}"
        try:
            self.ram_mb()
            self.image_format(image)
        except BackendError as exc:
            return False, str(exc)
        return True, "QEMU, adb, and Android image found"

    def _qemu_command(self, image: Path) -> list[str]:
        # KVM can accelerate x86 guests only on an x86_64 host. A Raspberry Pi
        # may expose /dev/kvm for ARM guests, which cannot accelerate x86 QEMU.
        host_is_x86 = platform.machine().lower() in {"x86_64", "amd64"}
        accel = ["-enable-kvm"] if host_is_x86 and Path("/dev/kvm").exists() else []
        return [
            "qemu-system-x86_64",
            *accel,
            "-m", str(self.ram_mb()),
            "-smp", str(max(2, os.cpu_count() or 2)),
            "-drive", f"file={image},format={self.image_format(image)},if=virtio",
            "-netdev", f"user,id=net0,hostfwd=tcp:127.0.0.1:{ADB_PORT}-:5555",
            "-device", "virtio-net-pci,netdev=net0",
            "-vga", "virtio",
        ]

    def _adb(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["adb", *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise BackendError(f"adb {' '.join(args)} timed out") from exc
        except OSError as exc:
            raise BackendError(f"Could not run adb: {exc}") from exc

    @staticmethod
    def _qemu_log_tail(log_file: TextIO, limit: int = 2000) -> str:
        try:
            log_file.flush()
            log_file.seek(0)
            return log_file.read()[-limit:].strip()
        except (OSError, ValueError):
            return ""

    def _wait_for_boot(self, process: subprocess.Popen[bytes], log_file: TextIO) -> None:
        serial = f"127.0.0.1:{ADB_PORT}"
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        last_connect = 0.0
        while time.monotonic() < deadline:
            exit_code = process.poll()
            if exit_code is not None:
                details = self._qemu_log_tail(log_file)
                suffix = f" QEMU output: {details}" if details else ""
                raise BackendError(f"QEMU exited before Android booted (exit code {exit_code}).{suffix}")

            now = time.monotonic()
            if now - last_connect >= 5:
                self._adb("connect", serial, timeout=ADB_POLL_TIMEOUT_S)
                last_connect = now

            result = self._adb(
                "-s", serial, "shell", "getprop", "sys.boot_completed",
                timeout=ADB_POLL_TIMEOUT_S,
            )
            if result.returncode == 0 and result.stdout.strip() == "1":
                if process.poll() is None:
                    return
            time.sleep(2)

        raise BackendError("Android did not finish booting within 5 minutes. Check the QEMU window and image.")

    def run(self, options: RunOptions) -> None:
        ok, reason = self.is_available()
        if not ok:
            raise BackendError(reason)

        image = self.image_path()
        if image is None:
            raise BackendError("APK_ANYWHERE_IMAGE is not set")

        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as qemu_log:
            try:
                process = subprocess.Popen(
                    self._qemu_command(image),
                    stdout=subprocess.DEVNULL,
                    stderr=qemu_log,
                    **_detached_process_kwargs(),
                )
            except OSError as exc:
                raise BackendError(f"Could not start QEMU: {exc}") from exc

            print("Booting Android in QEMU. This can take several minutes the first time.")
            self._wait_for_boot(process, qemu_log)

        serial = f"127.0.0.1:{ADB_PORT}"
        install = self._adb("-s", serial, "install", "-r", str(options.apk_path), timeout=600)
        if install.returncode != 0 or "Success" not in install.stdout:
            details = install.stderr.strip() or install.stdout.strip() or "no error output"
            raise BackendError(f"QEMU/Android install failed: {details}")

        package = options.package or apk_tools.read_package_name(options.apk_path, options.aapt)
        if package is None:
            print("Installed. Could not determine the package name; use --package to launch it.")
            return

        launch = self._adb(
            "-s", serial, "shell", "monkey", "-p", package,
            "-c", "android.intent.category.LAUNCHER", "1", timeout=60,
        )
        if launch.returncode != 0:
            details = launch.stderr.strip() or launch.stdout.strip() or "no error output"
            raise BackendError(f"QEMU/Android launch failed: {details}")
        print(f"Launched {package} in QEMU.")


def _detached_process_kwargs() -> dict[str, int | bool]:
    """Return subprocess flags that keep a backend process independent of the CLI."""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


BACKENDS: dict[str, type[Backend]] = {
    WaydroidBackend.name: WaydroidBackend,
    QemuBackend.name: QemuBackend,
}


def get_backend(name: str) -> Backend:
    """Return a backend instance by name."""
    try:
        return BACKENDS[name]()
    except KeyError as exc:
        raise BackendError(f"Unknown backend: {name}") from exc
