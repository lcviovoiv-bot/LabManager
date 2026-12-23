#!/usr/bin/env bash
# LabManager V2.0 — 宿主机硬件指纹只读采集脚本（兼容 Linux 与 macOS）
# 注意：采集失败的因子输出空字符串 ""，绝不哈希字面量 "unknown"，防止多台主机碰撞。
set -euo pipefail

OUT_PATH="${1:-/var/lib/labmanager/host-fingerprint.json}"
mkdir -p "$(dirname "$OUT_PATH")"

hash_val() {
  local raw="$1"
  if [[ -z "$raw" || "$raw" == "unknown" ]]; then
    printf ''
    return
  fi
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s' "$raw" | sha256sum | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    printf '%s' "$raw" | shasum -a 256 | awk '{print $1}'
  else
    echo "ERROR: Neither sha256sum nor shasum found." >&2
    exit 1
  fi
}

DMI_UUID=""
if [[ -r /sys/class/dmi/id/product_uuid ]]; then
  DMI_UUID="$(tr -d '[:space:]' < /sys/class/dmi/id/product_uuid)"
elif command -v ioreg >/dev/null 2>&1; then
  DMI_UUID="$(ioreg -rd1 -c IOPlatformExpertDevice | awk -F'"' '/IOPlatformUUID/{print $4}')"
fi

NIC_MAC=""
if [[ -d /sys/class/net ]]; then
  FIRST_NIC="$(ls /sys/class/net | grep -vE '^(lo|docker|br-|veth)' | head -n 1 || true)"
  if [[ -n "$FIRST_NIC" && -r "/sys/class/net/${FIRST_NIC}/address" ]]; then
    NIC_MAC="$(tr -d '[:space:]' < "/sys/class/net/${FIRST_NIC}/address")"
  fi
elif command -v ifconfig >/dev/null 2>&1; then
  NIC_MAC="$(ifconfig en0 2>/dev/null | awk '/ether/{print $2; exit}' || true)"
fi

DISK_UUID=""
if command -v lsblk >/dev/null 2>&1 && command -v findmnt >/dev/null 2>&1; then
  DISK_UUID="$(lsblk -no UUID "$(findmnt -no SOURCE /)" 2>/dev/null | head -n 1 | tr -d '[:space:]' || true)"
elif command -v diskutil >/dev/null 2>&1; then
  DISK_UUID="$(diskutil info / 2>/dev/null | awk -F': *' '/Volume UUID/{print $2; exit}' | tr -d '[:space:]' || true)"
fi

TMP_PATH="$(mktemp "$(dirname "$OUT_PATH")/.host-fp.XXXXXX")"
cat > "$TMP_PATH" <<EOF
{
  "dmiUuidHash": "$(hash_val "$DMI_UUID")",
  "nicMacHash": "$(hash_val "$NIC_MAC")",
  "diskUuidHash": "$(hash_val "$DISK_UUID")",
  "collectedAt": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF

chmod 444 "$TMP_PATH"
mv -f "$TMP_PATH" "$OUT_PATH"
echo "Host fingerprint generated at: $OUT_PATH"
