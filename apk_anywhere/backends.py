"""Backends that install and launch APKs: Waydroid on Linux, QEMU elsewhere."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TextIO

from . import apk as apk_tools
from .packages import PackageError, PreparedPackage, prepare_package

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



def _bundletool_command() -> list[str] | None:
    configured = os.environ.get("APK_ANYWHERE_BUNDLETOOL")
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            if path.suffix.lower() == ".jar":
                java = shutil.which("java")
                return [java, "-jar", str(path)] if java else None
            return [str(path)]
        found = shutil.which(configured)
        if found:
            return [found]
    executable = shutil.which("bundletool")
    if executable:
        return [executable]
    jar = os.environ.get("APK_ANYWHERE_BUNDLETOOL_JAR") or os.environ.get("BUNDLETOOL_JAR")
    java = shutil.which("java")
    if jar and Path(jar).expanduser().is_file() and java:
        return [java, "-jar", str(Path(jar).expanduser())]
    return None


def _require_bundletool_if_needed(bundle: PreparedPackage) -> None:
    if (bundle.bundletool_archive is not None or bundle.app_bundle is not None) and _bundletool_command() is None:
        raise BackendError(
            "This package needs Google's bundletool and Java. Install bundletool, then set "
            "APK_ANYWHERE_BUNDLETOOL to its executable or APK_ANYWHERE_BUNDLETOOL_JAR to the JAR path."
        )


def _run_bundletool(args: list[str], timeout: int = 600) -> None:
    command = _bundletool_command()
    if command is None:
        raise BackendError("Google bundletool and Java are required for this package.")
    try:
        result = subprocess.run(
            [*command, *args], capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise BackendError(f"bundletool {args[0]} timed out") from exc
    except OSError as exc:
        raise BackendError(f"Could not run bundletool: {exc}") from exc
    if result.returncode != 0:
        details = result.stderr.strip() or result.stdout.strip() or "no error output"
        raise BackendError(f"bundletool failed: {details}")


def _extract_device_apks(bundle: PreparedPackage, serial: str, aapt: str | None) -> None:
    if bundle.bundletool_archive is None and bundle.app_bundle is None:
        return
    workspace = bundle.workspace
    if workspace is None:
        raise BackendError("Internal error: APK bundle extraction workspace is missing")
    if bundle.app_bundle is not None:
        built_apks = workspace / "built-from-aab.apks"
        _run_bundletool([
            "build-apks", f"--bundle={bundle.app_bundle}", f"--output={built_apks}", "--overwrite"
        ])
        bundle.bundletool_archive = built_apks
    if bundle.bundletool_archive is None:
        raise BackendError("Internal error: no APK set was provided for bundletool")
    device_spec = workspace / "device-spec.json"
    output_dir = workspace / "device-apks"
    output_dir.mkdir(parents=True, exist_ok=True)
    _run_bundletool([
        "get-device-spec", f"--output={device_spec}",
        f"--device-id={serial}"
    ])
    _run_bundletool([
        "extract-apks", f"--apks={bundle.bundletool_archive}",
        f"--device-spec={device_spec}", f"--output-dir={output_dir}"
    ])
    apks = [item for item in output_dir.rglob("*.apk") if item.is_file()]
    if not apks:
        raise BackendError("bundletool selected no APKs for this Android device")
    try:
        for item in apks:
            apk_tools.validate(item)
    except apk_tools.ApkError as exc:
        raise BackendError(f"bundletool produced an invalid APK: {exc}") from exc
    metadata = [(item, apk_tools.read_apk_metadata(item, aapt)) for item in apks]
    package_names = {item.package_name for _, item in metadata if item is not None}
    if len(package_names) > 1:
        raise BackendError("bundletool selected APKs belonging to different packages")
    bases = [item for item, meta in metadata if meta is not None and meta.split_name is None]
    if len(bases) == 1:
        base = bases[0]
    elif len(bases) > 1:
        raise BackendError("bundletool selected more than one base APK")
    else:
        named = [item for item in apks if item.name.lower() in {"base.apk", "base-master.apk", "universal.apk"}]
        if len(named) != 1:
            raise BackendError("Could not identify the base APK selected by bundletool. Install aapt/aapt2.")
        base = named[0]
    bundle.apk_files = [base] + sorted((item for item in apks if item != base), key=lambda p: str(p).lower())
    bundle.package_name = next(iter(package_names), None)


def _install_apk_set(
    adb: Callable[..., subprocess.CompletedProcess[str]],
    serial: str,
    bundle: PreparedPackage,
    aapt: str | None,
) -> str | None:
    if bundle.bundletool_archive is not None or bundle.app_bundle is not None:
        _extract_device_apks(bundle, serial, aapt)
    if not bundle.apk_files:
        raise BackendError("No APK files are available to install")
    if len(bundle.apk_files) == 1:
        result = adb("-s", serial, "install", "-r", str(bundle.apk_files[0]), timeout=600)
    else:
        result = adb(
            "-s", serial, "install-multiple", "-r",
            *(str(item) for item in bundle.apk_files), timeout=900
        )
    if result.returncode != 0:
        details = result.stderr.strip() or result.stdout.strip() or "no error output"
        raise BackendError(f"Android APK installation failed: {details}")
    package = bundle.package_name
    if package is None:
        package = apk_tools.read_package_name(bundle.apk_files[0], aapt)
    return package


def _push_obb_files(
    adb: Callable[..., subprocess.CompletedProcess[str]],
    serial: str,
    bundle: PreparedPackage,
    package: str | None,
) -> None:
    if not bundle.obb_files:
        return
    if not package:
        raise BackendError("The bundle contains OBB data, but its package name could not be detected. Use --package.")
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", package):
        raise BackendError(f"Invalid Android package name for OBB placement: {package!r}")
    for local_path, relative in bundle.obb_files:
        parts = Path(relative).parts
        if not parts or parts[0] != package or any(part in ("", ".", "..") for part in parts):
            raise BackendError(f"OBB path does not match package {package}: {relative}")
        remote = "/sdcard/Android/obb/" + "/".join(parts)
        mkdir = adb("-s", serial, "shell", "mkdir", "-p", remote.rsplit("/", 1)[0], timeout=60)
        if mkdir.returncode != 0:
            details = mkdir.stderr.strip() or mkdir.stdout.strip() or "no error output"
            raise BackendError(f"Could not create Android OBB directory: {details}")
        pushed = adb("-s", serial, "push", str(local_path), remote, timeout=600)
        if pushed.returncode != 0:
            details = pushed.stderr.strip() or pushed.stdout.strip() or "no error output"
            raise BackendError(f"Could not copy OBB data: {details}")


def _launch_with_adb(adb: Callable[..., subprocess.CompletedProcess[str]], serial: str, package: str) -> None:
    result = adb(
        "-s", serial, "shell", "monkey", "-p", package,
        "-c", "android.intent.category.LAUNCHER", "1", timeout=60
    )
    if result.returncode != 0:
        details = result.stderr.strip() or result.stdout.strip() or "no error output"
        raise BackendError(f"Android app launch failed: {details}")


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
        session_running = status.returncode == 0 and bool(
            re.search(r"Session:\s*RUNNING", status.stdout, re.IGNORECASE)
        )
        if session_running:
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
            session_running = status.returncode == 0 and bool(
                re.search(r"Session:\s*RUNNING", status.stdout, re.IGNORECASE)
            )
            if session_running:
                return
        raise BackendError("Waydroid session did not start within 5 minutes")

    def _connect_adb(self) -> str:
        self._ensure_session()
        status = self._waydroid("status", timeout=30)
        output = status.stdout + "\n" + status.stderr
        match = re.search(r"IP\s+address\s*:\s*(\d{1,3}(?:\.\d{1,3}){3})", output, re.IGNORECASE)
        if not match:
            raise BackendError("Could not find Waydroid's IP address. Check that the Android session is running.")
        endpoint = f"{match.group(1)}:5555"
        try:
            subprocess.run(["adb", "connect", endpoint], capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BackendError(f"Could not connect ADB to Waydroid: {exc}") from exc
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = subprocess.run(
                ["adb", "-s", endpoint, "get-state"],
                capture_output=True, text=True, timeout=15, check=False
            )
            if state.returncode == 0 and state.stdout.strip() == "device":
                return endpoint
            time.sleep(2)
        raise BackendError(f"Could not connect ADB to Waydroid at {endpoint}. Enable Android debugging in Waydroid.")

    def _adb(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(["adb", *args], capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise BackendError(f"adb {' '.join(args)} timed out") from exc
        except OSError as exc:
            raise BackendError(f"Could not run adb: {exc}") from exc

    def run(self, options: RunOptions) -> None:
        ok, reason = self.is_available()
        if not ok:
            raise BackendError(reason)
        try:
            with prepare_package(options.apk_path, options.aapt) as bundle:
                _require_bundletool_if_needed(bundle)
                try:
                    serial = self._connect_adb()
                except BackendError:
                    if len(bundle.apk_files) == 1 and not bundle.obb_files and bundle.bundletool_archive is None and bundle.app_bundle is None:
                        install = self._waydroid("app", "install", str(bundle.apk_files[0]), timeout=600)
                        if install.returncode != 0:
                            details = install.stderr.strip() or install.stdout.strip() or "no error output"
                            raise BackendError(f"Waydroid install failed: {details}")
                        package = options.package or bundle.package_name
                        if package is None:
                            print("Installed. Could not determine the package name; use --package to launch it.")
                            return
                        launch = self._waydroid("app", "launch", package, timeout=60)
                        if launch.returncode != 0:
                            details = launch.stderr.strip() or launch.stdout.strip() or "no error output"
                            raise BackendError(f"Waydroid launch failed: {details}")
                        print(f"Launched {package} in Waydroid.")
                        return
                    raise
                package = _install_apk_set(self._adb, serial, bundle, options.aapt)
                package = options.package or package
                _push_obb_files(self._adb, serial, bundle, package)
                if package is None:
                    print("Installed. Could not determine the package name; use --package to launch it.")
                    return
                launch = self._waydroid("app", "launch", package, timeout=60)
                if launch.returncode != 0:
                    details = launch.stderr.strip() or launch.stdout.strip() or "no error output"
                    raise BackendError(f"Waydroid launch failed: {details}")
                print(f"Launched {package} in Waydroid.")
        except PackageError as exc:
            raise BackendError(str(exc)) from exc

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
        try:
            with prepare_package(options.apk_path, options.aapt) as bundle:
                _require_bundletool_if_needed(bundle)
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
                package = _install_apk_set(self._adb, serial, bundle, options.aapt)
                package = options.package or package
                _push_obb_files(self._adb, serial, bundle, package)
                if package is None:
                    print("Installed. Could not determine the package name; use --package to launch it.")
                    return
                _launch_with_adb(self._adb, serial, package)
                print(f"Launched {package} in QEMU.")
        except PackageError as exc:
            raise BackendError(str(exc)) from exc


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
