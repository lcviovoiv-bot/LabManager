#!/usr/bin/env bash
# LabManager V2.0 — 每日自动备份脚本（MySQL + License 心跳 + 共享文件卷 + MinIO，原子写入，保留 30 天）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${ENV_FILE:-${DEPLOY_DIR}/.env}"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
else
  echo "ERROR: ${ENV_FILE} not found. Refusing to run backup with missing credentials." >&2
  exit 1
fi

: "${MYSQL_USER:=labmanager}"
: "${MYSQL_DATABASE:=labmanager}"
: "${MYSQL_PASSWORD:?MYSQL_PASSWORD must be set in ${ENV_FILE}}"
: "${MINIO_BUCKET:=labmanager-files}"

BACKUP_DIR="${BACKUP_DIR:-/var/backups/labmanager}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
STAMP="$(date +%Y%m%d_%H%M%S)"
STAGING="${BACKUP_DIR}/.${STAMP}.tmp"
TARGET="${BACKUP_DIR}/${STAMP}"

mkdir -p "$STAGING"
trap 'rm -rf "$STAGING"' ERR

echo "[1/5] Backing up MySQL database (atomic)..."
docker exec -e MYSQL_PWD="${MYSQL_PASSWORD}" labmanager-mysql mysqldump \
  --single-transaction \
  --routines \
  --triggers \
  -u"${MYSQL_USER}" \
  "${MYSQL_DATABASE}" > "${STAGING}/labmanager.sql"

echo "[2/5] Backing up License & monotonic heartbeat files..."
LICENSE_DIR="${DEPLOY_DIR}/data/license"
if [[ -d "$LICENSE_DIR" ]]; then
  cp -a "$LICENSE_DIR" "${STAGING}/license"
else
  echo "  Warning: ${LICENSE_DIR} not found, skipping license backup."
fi

echo "[3/5] Backing up shared files volume (./data/files)..."
FILES_DIR="${DEPLOY_DIR}/data/files"
if [[ -d "$FILES_DIR" ]]; then
  cp -a "$FILES_DIR" "${STAGING}/files"
else
  echo "  Info: ${FILES_DIR} not found, skipping local files volume backup."
fi

echo "[4/5] Mirroring MinIO bucket (if mc is installed)..."
if command -v mc >/dev/null 2>&1; then
  mc mirror --overwrite local-minio/"${MINIO_BUCKET}" "${STAGING}/minio"
else
  echo "  Warning: MinIO client 'mc' not found, skipping object mirror."
fi

mv "$STAGING" "$TARGET"

echo "[5/5] Pruning backups older than ${RETENTION_DAYS} days..."
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION_DAYS" -exec rm -rf {} +

echo "Backup finished atomically: ${TARGET}"
