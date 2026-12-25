#!/usr/bin/env bash
# LabManager V2.0 — 每日自动备份脚本（MySQL + License 心跳 + 共享文件卷 + MinIO，原子写入，保留 30 天）
set -euo pipefail
umask 077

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

# ---- 安全校验：避免误删系统目录或非法保留天数 ----
if [[ -z "$BACKUP_DIR" || "$BACKUP_DIR" != /* ]]; then
  echo "ERROR: BACKUP_DIR must be an absolute path, got: '${BACKUP_DIR}'" >&2
  exit 1
fi
BACKUP_DIR="${BACKUP_DIR%/}"
if [[ -z "$BACKUP_DIR" || ${#BACKUP_DIR} -lt 6 ]]; then
  echo "ERROR: BACKUP_DIR is too shallow to be safe: '${BACKUP_DIR}'" >&2
  exit 1
fi
case "$BACKUP_DIR" in
  /|/bin|/sbin|/usr|/etc|/var|/home|/root|/boot|/lib|/lib64|/opt|/dev|/proc|/sys|/tmp|/private|/System|/Applications|/Users|/Library)
    echo "ERROR: refusing unsafe BACKUP_DIR: '${BACKUP_DIR}'" >&2
    exit 1
    ;;
esac
if [[ -n "${HOME:-}" && "$BACKUP_DIR" == "$HOME" ]]; then
  echo "ERROR: refusing to use HOME as BACKUP_DIR: '${BACKUP_DIR}'" >&2
  exit 1
fi
if [[ ! "$RETENTION_DAYS" =~ ^[1-9][0-9]*$ ]]; then
  echo "ERROR: RETENTION_DAYS must be a positive integer, got: '${RETENTION_DAYS}'" >&2
  exit 1
fi

STAMP="$(date +%Y%m%d_%H%M%S)"
STAGING="${BACKUP_DIR}/.${STAMP}.tmp"
TARGET="${BACKUP_DIR}/${STAMP}"
LOCK_FILE="${BACKUP_DIR}/.labmanager-backup.lock"

mkdir -p "$BACKUP_DIR"
if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    echo "ERROR: another backup process is already running (lock: ${LOCK_FILE})." >&2
    exit 1
  fi
fi

mkdir -p "$STAGING"
cleanup_staging() {
  if [[ -n "${STAGING:-}" && -d "$STAGING" ]]; then
    rm -rf -- "$STAGING"
  fi
}
trap cleanup_staging EXIT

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

echo "[4/5] Mirroring MinIO bucket (if labmanager-minio is running and mc is installed)..."
if docker ps --filter "name=^/labmanager-minio$" --filter "status=running" -q | grep -q .; then
  if command -v mc >/dev/null 2>&1; then
    mc mirror --overwrite local-minio/"${MINIO_BUCKET}" "${STAGING}/minio"
  else
    echo "  Warning: labmanager-minio is running but 'mc' client not found, skipping object mirror."
  fi
else
  echo "  Info: labmanager-minio container not running (standard profile), skipping MinIO mirror."
fi

mv "$STAGING" "$TARGET"
STAGING=""

echo "[5/5] Pruning backups older than ${RETENTION_DAYS} days..."
# 仅清理符合 YYYYMMDD_HHMMSS 命名的时间戳备份目录与超过 1 天的残留 .tmp 暂存目录，不触碰其他文件
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d \
  -name '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]_[0-9][0-9][0-9][0-9][0-9][0-9]' \
  -mtime +"$RETENTION_DAYS" -print0 | while IFS= read -r -d '' old_dir; do
    echo "  Removing expired backup: ${old_dir}"
    rm -rf -- "$old_dir"
  done
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '.*.tmp' -mtime +1 -print0 | while IFS= read -r -d '' stale_tmp; do
  echo "  Removing stale staging dir: ${stale_tmp}"
  rm -rf -- "$stale_tmp"
done

echo "Backup finished atomically: ${TARGET}"
