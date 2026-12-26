"""Tests for APK bundle preparation and safe archive handling."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from apk_anywhere.packages import PackageError, prepare_package, validate_input


def make_apk(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"binary manifest placeholder")
        archive.writestr("classes.dex", b"dex")
    return path


class PackagePreparationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_xapk_extracts_base_and_split_apks(self) -> None:
        base = make_apk(self.root / "base.apk")
        split = make_apk(self.root / "split_config.en.apk")
        bundle = self.root / "game.xapk"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(base, "base.apk")
            archive.write(split, "split_config.en.apk")
            archive.writestr("manifest.json", json.dumps({"package_name": "com.example.game"}))
        with prepare_package(bundle) as prepared:
            self.assertEqual([p.name for p in prepared.apk_files], ["base.apk", "split_config.en.apk"])
            self.assertEqual(prepared.package_name, "com.example.game")

    def test_apkm_is_treated_as_a_split_bundle(self) -> None:
        base = make_apk(self.root / "base.apk")
        split = make_apk(self.root / "split_config.arm64_v8a.apk")
        bundle = self.root / "game.apkm"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(base, "base.apk")
            archive.write(split, "split_config.arm64_v8a.apk")
        with prepare_package(bundle) as prepared:
            self.assertEqual(len(prepared.apk_files), 2)
            self.assertEqual(prepared.apk_files[0].name, "base.apk")

    def test_apks_prefers_universal_apk_when_present(self) -> None:
        universal = make_apk(self.root / "universal.apk")
        bundle = self.root / "game.apks"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(universal, "splits/universal.apk")
            archive.writestr("toc.pb", b"table of contents")
        with prepare_package(bundle) as prepared:
            self.assertEqual(len(prepared.apk_files), 1)
            self.assertEqual(prepared.apk_files[0].name, "universal.apk")
            self.assertIsNone(prepared.bundletool_archive)

    def test_apks_without_universal_requires_bundletool(self) -> None:
        base = make_apk(self.root / "base.apk")
        bundle = self.root / "game.apks"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(base, "splits/base-master.apk")
            archive.writestr("toc.pb", b"table of contents")
        with prepare_package(bundle) as prepared:
            self.assertEqual(prepared.bundletool_archive, bundle.resolve())
            self.assertFalse(prepared.apk_files)

    def test_aab_is_deferred_to_bundletool(self) -> None:
        bundle = self.root / "app.aab"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("BundleConfig.pb", b"bundle config")
            archive.writestr("base/manifest/AndroidManifest.xml", b"manifest")
        with prepare_package(bundle) as prepared:
            self.assertEqual(prepared.app_bundle, bundle.resolve())
            self.assertIsNotNone(prepared.workspace)

    def test_xapk_expansion_data_is_extracted(self) -> None:
        base = make_apk(self.root / "base.apk")
        bundle = self.root / "game.xapk"
        obb_name = "Android/obb/com.example.game/main.5.com.example.game.obb"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(base, "base.apk")
            archive.writestr(obb_name, b"obb contents")
        with prepare_package(bundle) as prepared:
            self.assertEqual(prepared.package_name, "com.example.game")
            self.assertEqual(len(prepared.obb_files), 1)
            self.assertEqual(prepared.obb_files[0][1], "com.example.game/main.5.com.example.game.obb")
            self.assertEqual(prepared.obb_files[0][0].read_bytes(), b"obb contents")

    def test_split_apk_folder_is_accepted(self) -> None:
        folder = self.root / "split-set"
        base = make_apk(folder / "base.apk")
        self.assertEqual(validate_input(folder), folder.resolve())
        with prepare_package(folder) as prepared:
            self.assertEqual(prepared.apk_files, [base.resolve()])

    def test_zip_path_traversal_is_rejected(self) -> None:
        base = make_apk(self.root / "base.apk")
        bundle = self.root / "bad.xapk"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(base, "../outside.apk")
        with self.assertRaises(PackageError):
            with prepare_package(bundle):
                pass

    def test_non_archive_xapk_is_rejected(self) -> None:
        bundle = self.root / "broken.xapk"
        bundle.write_text("not a ZIP file")
        with self.assertRaises(PackageError):
            validate_input(bundle)

    def test_standalone_obb_is_rejected(self) -> None:
        obb = self.root / "main.1.com.example.app.obb"
        obb.write_bytes(b"data")
        with self.assertRaisesRegex(PackageError, "not an installable app"):
            validate_input(obb)


if __name__ == "__main__":
    unittest.main()
