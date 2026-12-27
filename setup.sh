#!/usr/bin/env bash
# Install Android Anywhere's ADB + scrcpy dependencies and command launcher.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

if [[ ! -d "$ROOT/apk_anywhere" ]]; then
    echo "Run this setup script from a complete Android Anywhere checkout." >&2
    exit 1
fi

if [[ ! -f /etc/os-release ]]; then
    echo "Cannot identify this Linux distribution." >&2
    exit 1
fi
# shellcheck disable=SC1091
source /etc/os-release

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This setup script currently supports Debian-based Linux (including Raspberry Pi OS)." >&2
    exit 1
fi

SUDO=()
if [[ "$EUID" -ne 0 ]]; then
    if ! command -v sudo >/dev/null 2>&1; then
        echo "sudo is required to install system packages." >&2
        exit 1
    fi
    SUDO=(sudo)
fi

echo "==> Installing ADB and scrcpy"
"${SUDO[@]}" apt-get update

if ! "${SUDO[@]}" apt-get install -y adb scrcpy ca-certificates python3; then
    if [[ "${VERSION_CODENAME:-}" == "trixie" ]]; then
        echo "==> scrcpy is not available from the enabled Trixie repositories; enabling Trixie backports"
        BACKPORTS_FILE="/etc/apt/sources.list.d/android-anywhere-backports.list"
        printf '%s\n' "deb https://deb.debian.org/debian trixie-backports main contrib" |
            "${SUDO[@]}" tee "$BACKPORTS_FILE" >/dev/null
        "${SUDO[@]}" apt-get update
        "${SUDO[@]}" apt-get install -y -t trixie-backports adb scrcpy ca-certificates python3
    else
        echo "Package installation failed. Check your APT sources and try again." >&2
        exit 1
    fi
fi

command -v adb >/dev/null 2>&1 || { echo "adb was not installed." >&2; exit 1; }
command -v scrcpy >/dev/null 2>&1 || { echo "scrcpy was not installed." >&2; exit 1; }

echo "==> Installing the android-anywhere command"
"${SUDO[@]}" install -d -m 755 /usr/local/lib/android-anywhere
"${SUDO[@]}" rm -rf /usr/local/lib/android-anywhere/apk_anywhere
"${SUDO[@]}" cp -a "$ROOT/apk_anywhere" /usr/local/lib/android-anywhere/

"${SUDO[@]}" tee /usr/local/bin/android-anywhere >/dev/null <<'LAUNCHER'
#!/usr/bin/env bash
export PYTHONPATH="/usr/local/lib/android-anywhere"
exec python3 -m apk_anywhere "$@"
LAUNCHER
"${SUDO[@]}" chmod 755 /usr/local/bin/android-anywhere

echo
echo "Setup complete."
echo "Connect your Android phone, enable USB debugging, and approve the computer prompt."
echo "List devices:  android-anywhere devices"
echo "Control phone: android-anywhere phone"
echo "More options:  android-anywhere phone --help"
