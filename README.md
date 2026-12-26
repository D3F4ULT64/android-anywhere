# apk-anywhere

Install Android apps from APK files and common Android app bundle formats on supported Linux, Windows and macOS systems.

> **Status:** early-stage software. Waydroid on Raspberry Pi is experimental, and the QEMU backend depends on the Android image you provide. A successful archive parse does not guarantee that the app is compatible with the Android runtime, CPU architecture, or installed Android version.

## Supported input formats

| Input | What apk-anywhere does |
|---|---|
| `.apk` | Installs one APK. |
| `.xapk` | Extracts the APK set and any `Android/obb/<package>/` expansion files, then installs the APKs together. |
| `.apkm` | Extracts the APKMirror split set and installs the base APK plus splits together. |
| `.apks` | Uses `universal.apk` when present. Otherwise it uses Google's `bundletool` to select the correct device-specific APKs. |
| `.aab` | Uses `bundletool` to create a signed APK set, then selects the APKs for the connected Android device. The generated APKs use bundletool's debug key unless a signing configuration is added. |
| `.zip` | Treats a ZIP containing one app's APKs and optional OBB files as a bundle. |
| Folder | Installs the APK files in a folder as one split set; an `Android/obb/<package>/` folder is copied too. |

An `.obb` file by itself is expansion data, not an installable app. Supply the APK or bundle that belongs with it. Files must contain a valid Android package. With `aapt`/`aapt2` available, apk-anywhere checks that split APKs belong to the same package; without it, base-APK detection relies on common filenames and package launch may require `--package`.

### Bundletool requirement

A `.apks` file without a universal APK and every `.aab` file need Google's `bundletool` plus Java. Install the bundletool JAR and either:

- Put a `bundletool` executable on `PATH`, or
- Set `APK_ANYWHERE_BUNDLETOOL` to its executable path, or
- Set `APK_ANYWHERE_BUNDLETOOL_JAR` to the JAR path (with `java` on `PATH`).

Bundletool chooses splits for the connected device. This avoids trying to install incompatible ABI, density, or language variants together. See Google's [bundletool documentation](https://developer.android.com/tools/bundletool).

For `.xapk`, `.apkm`, and generic ZIP bundles, apk-anywhere uses `aapt` or `aapt2` (recommended) to identify the base APK and package name when filenames alone are not enough. Install Android SDK Build Tools and ensure `aapt` or `aapt2` is on `PATH`, or use `--aapt` to specify it. You can use `--package` when you need to provide the package name manually.

## Backends

| Host platform | Backend | Notes |
|---|---|---|
| Linux x86_64 | Waydroid | Preferred when Waydroid and binder are available. |
| Raspberry Pi 4/5, 64-bit Raspberry Pi OS | Waydroid | Experimental; requires compatible binder support. QEMU's Android-x86 emulation is a slow fallback. |
| Windows and macOS | QEMU + Android-x86 image | Experimental; requires a compatible QEMU build and Android-x86 image. |
| Other Linux systems | Waydroid or QEMU | The first ready backend is selected automatically. |

Split APK and OBB installation uses ADB. For Waydroid, the Android session must expose ADB on its IP address at port `5555`; enable Android debugging in Waydroid if it is disabled. Waydroid's CLI fallback can still install one ordinary `.apk` without ADB. The QEMU backend connects to ADB on host loopback port `5555`.

## Requirements

- Python 3.10 or newer.
- `adb` for split bundles and QEMU; `aapt` or `aapt2` is recommended for metadata detection.
- Waydroid and a binder device for the Waydroid backend.
- `qemu-system-x86_64` and an Android-x86 disk image for the QEMU backend.
- Java and bundletool for `.aab` and device-targeted `.apks` packages.

## Installation

```bash
git clone https://github.com/D3F4ULT64/apk-anywhere.git
cd apk-anywhere
python3 scripts/setup_env.py
```

On Windows, use `python` instead of `python3`. The setup script installs platform tools where it can; review its output. It does not download an Android system image or bundletool for QEMU/APKS/AAB use.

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
python3 -m apk_anywhere run path/to/app.xapk
python3 -m apk_anywhere run path/to/app.apks
python3 -m apk_anywhere run path/to/app.apkm
python3 -m apk_anywhere run path/to/app.aab
python3 -m apk_anywhere run path/to/split-apk-folder/
```

Force a backend or provide the package name manually:

```bash
python3 -m apk_anywhere run app.xapk --backend waydroid
python3 -m apk_anywhere run game.xapk --package com.example.game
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
python3 -m apk_anywhere run app.xapk --backend qemu
```

The Android image must support ADB over TCP on guest port 5555; apk-anywhere forwards this to `127.0.0.1:5555` on the host. On an ARM host such as Raspberry Pi, x86 Android emulation can be very slow.

## Testing

```bash
python3 -m unittest discover -s tests -v
python3 -m apk_anywhere --help
```

## Limitations

- Waydroid requires Linux, binder kernel support, a compatible graphics/session setup, and ADB access for split packages and OBB files.
- Raspberry Pi support is experimental. Android-x86 under QEMU is CPU-emulated on ARM hosts and can be very slow.
- QEMU does not provide an Android image; you must supply one that supports ADB over TCP.
- `aapt`/`aapt2` is recommended for identifying split APK metadata when bundle filenames do not clearly identify the base APK.
- Apps that rely on Google services, DRM, sensors, telephony, or a specific Android version may not work.
- Some `.apks` files include device-targeted variants. Bundletool is required when no universal APK is included.
- `.aab` packages are rebuilt and signed with a debug key by default. Replacing an existing release-signed app may require uninstalling it first, which removes its app data.
- Passing unit tests does not prove that a specific Android image or APK will run successfully.

## Licence

Copyright (c) D3F4ULT64. See [LICENSE](LICENSE) for details.
