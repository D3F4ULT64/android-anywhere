# apk-anywhere

Run Android `.apk` files on supported desktop Linux, Windows, and macOS systems. The project selects an installed Android runtime, installs the APK, and launches it when its package name can be detected.

> **Status:** early-stage software. Waydroid on Raspberry Pi is experimental, and the QEMU backend depends on the Android image you provide. Real Android hardware/runtime compatibility is not covered by the unit tests.

## Backends

| Host platform | Backend | Notes |
|---|---|---|
| Linux x86_64 | Waydroid | Preferred when Waydroid and binder are available. |
| Raspberry Pi 4/5, 64-bit Raspberry Pi OS | Waydroid | Experimental; requires a compatible kernel with binder support. QEMU's Android-x86 emulation is a slow fallback. |
| Windows and macOS | QEMU + Android-x86 image | Experimental; requires a compatible QEMU build and Android-x86 image. |
| Other Linux systems | Waydroid or QEMU | The first ready backend is selected automatically. |

The `run` command checks backend readiness before choosing one. Use `--backend` to force a specific backend.

## Requirements

- Python 3.10 or newer.
- `adb` for QEMU; `aapt` or `aapt2` is recommended for automatic package-name detection.
- Waydroid and a binder device for the Waydroid backend.
- `qemu-system-x86_64`, `adb`, and an Android-x86 disk image for the QEMU backend.

## Installation

```bash
git clone https://github.com/D3F4ULT64/apk-anywhere.git
cd apk-anywhere
python3 scripts/setup_env.py
```

On Windows, use `python` instead of `python3`. The setup script installs platform tools where it can; review its prompts and output. It does not download an Android system image for QEMU.

On Debian, Ubuntu, or Raspberry Pi OS, you can install Waydroid separately:

```bash
sudo bash scripts/install_waydroid_debian.sh
```

On Raspberry Pi OS, binder support may require a compatible kernel and this overlay in `/boot/firmware/config.txt`:

```ini
dtoverlay=binder
```

Reboot after changing the boot configuration, then run `python3 -m apk_anywhere doctor`. Adding the overlay alone does not guarantee that the running kernel includes binder support.

## Usage

Run commands from the repository directory:

```bash
python3 -m apk_anywhere doctor
python3 -m apk_anywhere run path/to/app.apk
```

Force a backend or provide the package name manually:

```bash
python3 -m apk_anywhere run app.apk --backend waydroid
python3 -m apk_anywhere run app.apk --backend qemu --package com.example.app
```

The `doctor` command reports the detected platform, tools, and readiness of each backend. Automatic selection uses the first ready backend: Waydroid first on Linux, QEMU first on other operating systems. If neither backend is ready, `run` prints the reasons and exits without trying to start an unavailable runtime.

## QEMU configuration

Set these environment variables before running the command:

| Variable | Default | Description |
|---|---|---|
| `APK_ANYWHERE_IMAGE` | unset | Path to an Android-x86 disk image. |
| `APK_ANYWHERE_IMAGE_FORMAT` | inferred from extension | `raw` or `qcow2`. |
| `APK_ANYWHERE_RAM_MB` | `4096` | VM memory in megabytes; minimum 1024. |

Example on Linux/macOS:

```bash
export APK_ANYWHERE_IMAGE="$HOME/Downloads/android-x86.img"
export APK_ANYWHERE_RAM_MB=4096
python3 -m apk_anywhere doctor
python3 -m apk_anywhere run app.apk --backend qemu
```

Use the equivalent environment-variable syntax in Windows PowerShell. The QEMU display is selected by the installed QEMU build. The Android image must support ADB over TCP on guest port 5555; apk-anywhere forwards this to `127.0.0.1:5555` on the host.

## Testing

```bash
python3 -m unittest discover -s tests -v
python3 -m apk_anywhere --help
```

## Limitations

- Waydroid requires Linux, binder kernel support, and a compatible graphics/session setup.
- Raspberry Pi support is experimental. Android-x86 under QEMU is CPU-emulated on ARM hosts and can be very slow.
- QEMU does not provide an Android image; you must supply one that supports ADB over TCP.
- Apps that rely on Google services, DRM, sensors, telephony, or specific Android versions may not work.
- Passing unit tests does not prove that a specific Android image or APK will run successfully.

## Licence

Copyright (c) D3F4ULT64. See [LICENSE](LICENSE) for details.
