"""Tests for parsing ADB device listings."""

from __future__ import annotations

import unittest

from apk_anywhere.phone import AdbDevice, parse_adb_devices


class ParseAdbDevicesTests(unittest.TestCase):
    def test_parses_authorized_usb_device(self) -> None:
        output = (
            "List of devices attached\n"
            "R58M123456A\tdevice product:example model:Example_Phone transport_id:1\n"
        )
        self.assertEqual(
            parse_adb_devices(output),
            [AdbDevice(
                "R58M123456A",
                "device",
                "product:example model:Example_Phone transport_id:1",
            )],
        )

    def test_parses_unauthorized_and_offline_devices(self) -> None:
        output = (
            "List of devices attached\n"
            "phone-one unauthorized usb:1-1\n"
            "phone-two offline\n"
        )
        devices = parse_adb_devices(output)
        self.assertEqual(
            devices,
            [
                AdbDevice("phone-one", "unauthorized", "usb:1-1"),
                AdbDevice("phone-two", "offline", ""),
            ],
        )

    def test_parses_no_permissions_state(self) -> None:
        output = (
            "List of devices attached\n"
            "phone-one no permissions (user in plugdev group)\n"
        )
        self.assertEqual(
            parse_adb_devices(output),
            [AdbDevice("phone-one", "no permissions", "(user in plugdev group)")],
        )

    def test_empty_listing(self) -> None:
        self.assertEqual(parse_adb_devices("List of devices attached\n\n"), [])


if __name__ == "__main__":
    unittest.main()
