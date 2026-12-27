#!/usr/bin/env bash
# Remove Waydroid and its Android data without purging shared LXC packages.
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
    echo "Run this script with sudo: sudo bash scripts/uninstall_waydroid_debian.sh" >&2
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This uninstaller supports Debian-based systems only." >&2
    exit 1
fi

echo "This removes Waydroid, its downloaded Android images, apps, and configuration."
echo "It leaves generic LXC/LXCFS packages installed because other software may use them."
read -r -p "Continue? [y/N] " answer
case "$answer" in
    y|Y|yes|YES) ;;
    *) echo "Cancelled."; exit 0 ;;
esac

echo "==> Stopping Waydroid"
systemctl disable --now waydroid-container.service 2>/dev/null || true

echo "==> Purging the Waydroid package"
if dpkg -s waydroid >/dev/null 2>&1; then
    apt-get purge -y waydroid
else
    echo "Waydroid package is not installed; removing any remaining data."
fi

echo "==> Removing Waydroid data and its APT source"
rm -rf /var/lib/waydroid /etc/waydroid /var/cache/waydroid /var/log/waydroid
rm -f /etc/apt/sources.list.d/waydroid.list
rm -f /etc/apt/sources.list.d/waydroid.sources
rm -f /usr/share/keyrings/waydroid.gpg
rm -f /etc/apt/keyrings/waydroid.gpg

systemctl daemon-reload
apt-get update

echo
echo "Waydroid and its Android data have been removed."
echo "Shared LXC packages were left alone."
