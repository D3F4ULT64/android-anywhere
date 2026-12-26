"""Tests for split APK and OBB install commands using mocked ADB."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from apk_anywhere.backends import BackendError, _install_apk_set, _push_obb_files
from apk_anywhere.packages import PreparedPackage


class InstallHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_one_apk_uses_adb_install(self) -> None:
        apk = self.root / "app.apk"
        apk.write_bytes(b"apk")
        calls = []

        def fake_adb(*args, timeout=120):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="Success", stderr="")

        package = _install_apk_set(
            fake_adb, "device-1",
            PreparedPackage(apk_files=[apk], package_name="com.example.app"),
            None,
        )
        self.assertEqual(package, "com.example.app")
        self.assertEqual(calls[0][2:5], ("install", "-r", str(apk)))

    def test_split_set_uses_install_multiple(self) -> None:
        base = self.root / "base.apk"
        split = self.root / "split_config.en.apk"
        base.write_bytes(b"base")
        split.write_bytes(b"split")
        calls = []

        def fake_adb(*args, timeout=120):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="Success", stderr="")

        _install_apk_set(fake_adb, "device-1", PreparedPackage(apk_files=[base, split]), None)
        self.assertEqual(calls[0][2:4], ("install-multiple", "-r"))
        self.assertEqual(calls[0][-2:], (str(base), str(split)))

    def test_install_failure_is_reported(self) -> None:
        apk = self.root / "app.apk"
        apk.write_bytes(b"apk")

        def failed_adb(*args, timeout=120):
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="INSTALL_FAILED")

        with self.assertRaisesRegex(BackendError, "INSTALL_FAILED"):
            _install_apk_set(failed_adb, "device-1", PreparedPackage(apk_files=[apk]), None)

    def test_obb_is_pushed_to_package_directory(self) -> None:
        obb = self.root / "main.5.com.example.app.obb"
        obb.write_bytes(b"obb")
        calls = []

        def fake_adb(*args, timeout=120):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        bundle = PreparedPackage(
            obb_files=[(obb, "com.example.app/main.5.com.example.app.obb")]
        )
        _push_obb_files(fake_adb, "device-1", bundle, "com.example.app")
        self.assertEqual(calls[0][3:], ("mkdir", "-p", "/sdcard/Android/obb/com.example.app"))
        self.assertEqual(
            calls[1][-1],
            "/sdcard/Android/obb/com.example.app/main.5.com.example.app.obb",
        )

    def test_obb_requires_package_name(self) -> None:
        obb = self.root / "main.5.com.example.app.obb"
        obb.write_bytes(b"obb")
        bundle = PreparedPackage(
            obb_files=[(obb, "com.example.app/main.5.com.example.app.obb")]
        )
        with self.assertRaisesRegex(BackendError, "package name"):
            _push_obb_files(lambda *args, **kwargs: None, "device-1", bundle, None)


if __name__ == "__main__":
    unittest.main()
