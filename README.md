# Android Anywhere

Control a **real Android phone** from your Linux desktop using ADB and scrcpy. Android Anywhere gives you a terminal command that opens a live phone window, so you can use your computer's mouse and keyboard to control the phone.

This project does **not** boot a second Android system and does not need Waydroid.

## Install

On Debian, Ubuntu, and Raspberry Pi OS:

```bash
git clone https://github.com/D3F4ULT64/android-anywhere.git
cd android-anywhere
bash setup.sh
```

The setup script installs ADB and scrcpy, then installs the `android-anywhere` command in `/usr/local/bin`. On Debian 13 / Raspberry Pi OS Trixie, it enables Debian Trixie backports if scrcpy is not available from the currently enabled repositories.

## Prepare your phone

1. On Android, open **Settings → About phone** and tap **Build number** seven times (the wording can differ by manufacturer).
2. Open **Developer options** and enable **USB debugging**.
3. Connect the phone to the computer with a USB cable that supports data.
4. Unlock the phone and approve the **Allow USB debugging?** prompt. Only authorize computers you trust.

## Use it

List connected phones:

```bash
android-anywhere devices
```

Open the phone and control it with your computer:

```bash
android-anywhere phone
```

The phone screen opens in a window. Use the mouse to tap and scroll, and the keyboard to type. Close the scrcpy window to disconnect.

If more than one phone is connected, choose one by its serial:

```bash
android-anywhere phone --serial YOUR_DEVICE_SERIAL
```

Optional display settings:

```bash
android-anywhere phone --max-size 1600
android-anywhere phone --no-audio
```

Check that the required programs are installed:

```bash
android-anywhere doctor
```

## Uninstall Waydroid

Android Anywhere's phone-control feature does not need Waydroid. To remove Waydroid and its downloaded Android images from a Debian-based system, run this from the repository:

```bash
sudo bash scripts/uninstall_waydroid_debian.sh
```

The script asks before deleting Waydroid's Android data. It deliberately leaves shared LXC/LXCFS packages installed.

## How it works

- **ADB** detects and authorizes the connected Android device.
- **scrcpy** mirrors the screen and forwards mouse and keyboard input.
- The scrcpy server is started on the phone when you connect; no rooted phone or permanently installed control app is required.

For technical details, see the [official scrcpy documentation](https://github.com/Genymobile/scrcpy).

## License

Copyright (c) D3F4ULT64. See [LICENSE](LICENSE) for details.
