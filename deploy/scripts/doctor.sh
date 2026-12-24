#!/usr/bin/env bash
# LabManager V2.0 — 内网部署一键自检脚本（make doctor）
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${ROOT_DIR}/deploy/.env"
CERTS_DIR="${ROOT_DIR}/deploy/certs"
FP_PATH="${HOST_FINGERPRINT_PATH:-/var/lib/labmanager/host-fingerprint.json}"

PASS=0
WARN=0
FAIL=0

ok()   { echo "  [OK]   $1"; PASS=$((PASS + 1)); }
warn() { echo "  [WARN] $1"; WARN=$((WARN + 1)); }
fail() { echo "  [FAIL] $1"; FAIL=$((FAIL + 1)); }

echo "=== LabManager V2.0 环境与安全自检 (make doctor) ==="

# 1. 基础命令检查
for cmd in python3 openssl git; do
  if command -v "$cmd" >/dev/null 2>&1; then
    ok "命令可用: $cmd ($(command -v "$cmd"))"
  else
    fail "缺少必需命令: $cmd"
  fi
done

for cmd in docker pnpm; do
  if command -v "$cmd" >/dev/null 2>&1; then
    ok "部署/构建工具可用: $cmd"
  else
    warn "本机未安装 $cmd（如仅在 CI/服务器构建可忽略）"
  fi
done

# 2. deploy/.env 与 Fail-Fast 强密钥检查
if [[ -f "$ENV_FILE" ]]; then
  ok "已找到环境配置: deploy/.env"
  # shellcheck disable=SC1090
  set -a; source "$ENV_FILE"; set +a
  for var in JWT_SECRET INITIAL_SUPERADMIN_PASSWORD MYSQL_PASSWORD MYSQL_ROOT_PASSWORD REDIS_PASSWORD; do
    val="${!var:-}"
    if [[ -z "$val" ]]; then
      fail "deploy/.env 中 ${var} 未配置（Fail-Fast 将拒绝启动）"
    elif [[ "$val" == *change_me* || "$val" == *REPLACE_WITH* ]]; then
      fail "deploy/.env 中 ${var} 仍为弱占位值"
    else
      ok "强密钥已配置: ${var}"
    fi
  done
  # MinIO 为 --profile full 可选增强组件，标准档不强制要求
  if [[ -n "${MINIO_SECRET_KEY:-}" ]]; then
    if [[ "$MINIO_SECRET_KEY" == *change_me* || "$MINIO_SECRET_KEY" == *REPLACE_WITH* ]]; then
      fail "deploy/.env 中 MINIO_SECRET_KEY 仍为弱占位值"
    else
      ok "可选组件密钥已配置: MINIO_SECRET_KEY"
    fi
  else
    warn "deploy/.env 中 MINIO_SECRET_KEY 未配置（标准档可不配置；启用 --profile full 前请补齐）"
  fi
  if [[ -n "${JWT_SECRET:-}" && ${#JWT_SECRET} -lt 32 ]]; then
    fail "JWT_SECRET 长度不足 32 字符（当前 ${#JWT_SECRET}）"
  fi
else
  warn "未找到 deploy/.env（请从 deploy/.env.example 复制并填入强密钥）"
fi

# 3. HTTPS 自签证书检查
if [[ -f "${CERTS_DIR}/server.crt" && -f "${CERTS_DIR}/server.key" ]]; then
  ok "HTTPS 证书已就绪: deploy/certs/server.{crt,key}"
else
  warn "未检测到 HTTPS 证书（可运行 ./deploy/scripts/init-self-signed-ca.sh 一键生成）"
fi

# 4. 宿主机只读硬件指纹检查
if [[ -r "$FP_PATH" ]]; then
  ok "宿主机硬件指纹文件可读: ${FP_PATH}"
else
  warn "宿主机硬件指纹文件不存在: ${FP_PATH}（部署前请运行 ./deploy/scripts/init-host-fingerprint.sh）"
fi

echo "=== 自检结果: PASS=${PASS}, WARN=${WARN}, FAIL=${FAIL} ==="
if [[ "$FAIL" -gt 0 ]]; then
  exit 1
fi
