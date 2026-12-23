#!/usr/bin/env bash
# LabManager V2.0 — 内网离线交付镜像打包脚本（Python FastAPI 单体）
set -euo pipefail

OUT_DIR="${1:-./dist-offline}"
mkdir -p "$OUT_DIR"

IMAGES=(
  "nginx:1.27-alpine"
  "mysql:8.0"
  "redis:7.2-alpine"
  "minio/minio:latest"
  "keking/kkfileview:4.4.0"
)

echo "[1/3] Building local FastAPI monolith image..."
docker compose -f deploy/docker-compose.yml build backend

echo "[2/3] Saving Docker images to tarball..."
docker save -o "${OUT_DIR}/labmanager-images.tar" "${IMAGES[@]}" labmanager-backend:latest
gzip -f "${OUT_DIR}/labmanager-images.tar"

echo "[3/3] Packaging deployment configs and scripts..."
tar -czf "${OUT_DIR}/labmanager-deploy-bundle.tar.gz" deploy/ db/ README.md
echo "Offline bundle ready in: ${OUT_DIR}"
