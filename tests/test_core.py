"""Core tests for apk-anywhere. Runs with ``python -m unittest`` or pytest."""

from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from apk_anywhere import apk as apk_tools
from apk_anywhere.backends import BACKENDS, BackendError, QemuBackend, get_backend
from apk_anywhere.cli import _find_ready_backend, build_parser, detect_default_backend


def make_apk(directory: Path, name: str = "test.apk", with_manifest: bool = True) -> Path:
    path = directory / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("classes.dex", b"dex\n035\x00")
        if with_manifest:
            archive.writestr("AndroidManifest.xml", b"\x03\x00\x08\x00")
    return path


class ValidateApkTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_accepts_valid_apk(self) -> None:
        apk_file = make_apk(self.dir)
        self.assertEqual(apk_tools.validate(apk_file), apk_file.resolve())

    def test_rejects_missing_file(self) -> None:
        with self.assertRaises(apk_tools.ApkError):
            apk_tools.validate(self.dir / "missing.apk")

    def test_rejects_wrong_extension(self) -> None:
        apk_file = make_apk(self.dir, name="test.zip")
        with self.assertRaises(apk_tools.ApkError):
            apk_tools.validate(apk_file)

    def test_rejects_non_zip(self) -> None:
        bogus = self.dir / "bogus.apk"
        bogus.write_bytes(b"not a zip file")
        with self.assertRaises(apk_tools.ApkError):
            apk_tools.validate(bogus)

    def test_rejects_zip_without_manifest(self) -> None:
        apk_file = make_apk(self.dir, with_manifest=False)
        with self.assertRaises(apk_tools.ApkError):
            apk_tools.validate(apk_file)

    def test_package_name_is_none_without_aapt(self) -> None:
        apk_file = make_apk(self.dir)
        self.assertIsNone(apk_tools.read_package_name(apk_file, None))


class BackendTests(unittest.TestCase):
    def test_registry_contains_expected_backends(self) -> None:
        self.assertEqual(set(BACKENDS), {"waydroid", "qemu"})

    def test_get_backend_returns_instance(self) -> None:
        self.assertEqual(get_backend("qemu").name, "qemu")

    def test_get_backend_rejects_unknown_name(self) -> None:
        with self.assertRaises(BackendError):
            get_backend("nonexistent")

    def test_qemu_ram_defaults_to_4096(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(QemuBackend().ram_mb(), 4096)

    def test_qemu_ram_rejects_non_integer(self) -> None:
        with patch.dict(os.environ, {"APK_ANYWHERE_RAM_MB": "lots"}):
            with self.assertRaises(BackendError):
                QemuBackend().ram_mb()

    def test_qemu_ram_rejects_too_little_memory(self) -> None:
        with patch.dict(os.environ, {"APK_ANYWHERE_RAM_MB": "512"}):
            with self.assertRaises(BackendError):
                QemuBackend().ram_mb()

    def test_qemu_image_format_uses_extension(self) -> None:
        backend = QemuBackend()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(backend.image_format(Path("android.img")), "raw")
            self.assertEqual(backend.image_format(Path("android.qcow2")), "qcow2")

    def test_qemu_image_format_can_be_configured(self) -> None:
        with patch.dict(os.environ, {"APK_ANYWHERE_IMAGE_FORMAT": "qcow2"}):
            self.assertEqual(QemuBackend().image_format(Path("android.img")), "qcow2")

    def test_qemu_image_format_rejects_unknown_value(self) -> None:
        with patch.dict(os.environ, {"APK_ANYWHERE_IMAGE_FORMAT": "vdi"}):
            with self.assertRaises(BackendError):
                QemuBackend().image_format(Path("android.img"))

    def test_qemu_on_arm_does_not_try_x86_kvm(self) -> None:
        backend = QemuBackend()
        with patch("apk_anywhere.backends.platform.machine", return_value="aarch64"), \
             patch("apk_anywhere.backends.Path.exists", return_value=True), \
             patch.dict(os.environ, {}, clear=True):
            command = backend._qemu_command(Path("android.img"))
        self.assertNotIn("-enable-kvm", command)

    def test_qemu_adb_forward_is_loopback_only(self) -> None:
        backend = QemuBackend()
        with patch("apk_anywhere.backends.platform.machine", return_value="x86_64"), \
             patch("apk_anywhere.backends.Path.exists", return_value=False), \
             patch.dict(os.environ, {}, clear=True):
            command = backend._qemu_command(Path("android.img"))
        netdev = command[command.index("-netdev") + 1]
        self.assertIn("hostfwd=tcp:127.0.0.1:5555-:5555", netdev)


class CliTests(unittest.TestCase):
    def test_parser_accepts_doctor(self) -> None:
        args = build_parser().parse_args(["doctor"])
        self.assertEqual(args.command, "doctor")

    def test_parser_accepts_run_with_backend(self) -> None:
        args = build_parser().parse_args(["run", "app.apk", "--backend", "qemu"])
        self.assertEqual(args.command, "run")
        self.assertEqual(args.backend, "qemu")

    def test_default_backend_is_known(self) -> None:
        self.assertIn(detect_default_backend(), BACKENDS)

    def test_default_backend_falls_back_to_first_ready_backend(self) -> None:
        class FakeBackend:
            def __init__(self, ready: bool) -> None:
                self.ready = ready

            def is_available(self) -> tuple[bool, str]:
                return self.ready, "ready" if self.ready else "not ready"

        with patch("apk_anywhere.cli._backend_order", return_value=["waydroid", "qemu"]), \
             patch("apk_anywhere.cli.get_backend", side_effect=lambda name: FakeBackend(name == "qemu")):
            self.assertEqual(_find_ready_backend(), "qemu")

    def test_default_backend_reports_when_none_are_ready(self) -> None:
        class FakeBackend:
            def is_available(self) -> tuple[bool, str]:
                return False, "missing test dependency"

        with patch("apk_anywhere.cli._backend_order", return_value=["waydroid", "qemu"]), \
             patch("apk_anywhere.cli.get_backend", return_value=FakeBackend()):
            with self.assertRaisesRegex(BackendError, "No Android backend is ready"):
                _find_ready_backend()


if __name__ == "__main__":
    unittest.main()
