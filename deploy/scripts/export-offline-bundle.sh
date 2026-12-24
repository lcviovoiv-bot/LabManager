#!/usr/bin/env bash
# LabManager V2.0 — 内网离线交付镜像打包脚本（Python FastAPI 单体 + PC/H5 前端静态产物）
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

OUT_DIR="${1:-./dist-offline}"
mkdir -p "$OUT_DIR"

IMAGES=(
  "nginx:1.27-alpine"
  "mysql:8.0"
  "redis:7.2-alpine"
  "keking/kkfileview:4.4.0"
  "minio/minio:latest"
)

echo "[1/4] Building frontend static bundles (apps/web, apps/h5)..."
if command -v pnpm >/dev/null 2>&1; then
  pnpm install --no-frozen-lockfile
  pnpm build
elif [[ -f "apps/web/dist/index.html" && -f "apps/h5/dist/index.html" ]]; then
  echo "  Warning: pnpm not found, reusing existing apps/web/dist and apps/h5/dist."
else
  echo "ERROR: pnpm is required to build apps/web and apps/h5 (no prebuilt dist found)." >&2
  exit 1
fi
if [[ ! -f "apps/web/dist/index.html" || ! -f "apps/h5/dist/index.html" ]]; then
  echo "ERROR: frontend build output missing (apps/web/dist or apps/h5/dist)." >&2
  exit 1
fi

echo "[2/4] Building local FastAPI monolith image..."
docker compose -f deploy/docker-compose.yml build backend

echo "[3/4] Saving Docker images to tarball..."
docker save -o "${OUT_DIR}/labmanager-images.tar" "${IMAGES[@]}" labmanager-backend:latest
gzip -f "${OUT_DIR}/labmanager-images.tar"

echo "[4/4] Packaging deployment configs, scripts and frontend dist..."
tar -czf "${OUT_DIR}/labmanager-deploy-bundle.tar.gz" \
  --exclude='deploy/data' \
  --exclude='deploy/certs' \
  --exclude='deploy/.env' \
  --exclude='deploy/host-fingerprint.json' \
  deploy/ db/ apps/web/dist apps/h5/dist README.md
echo "Offline bundle ready in: ${OUT_DIR}"
