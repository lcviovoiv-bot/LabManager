#!/usr/bin/env bash
# LabManager V2.0 — 内网自签 Root CA 与 HTTPS 服务器证书一键生成脚本（兼容 Linux / macOS）
# 用法：./deploy/scripts/init-self-signed-ca.sh [内网IP或域名，默认 labmanager.local] [输出目录，默认 deploy/certs]
set -euo pipefail

DOMAIN="${1:-labmanager.local}"
OUT_DIR="${2:-deploy/certs}"
mkdir -p "$OUT_DIR"

CA_KEY="${OUT_DIR}/rootCA.key"
CA_CRT="${OUT_DIR}/rootCA.crt"
SRV_KEY="${OUT_DIR}/server.key"
SRV_CSR="${OUT_DIR}/server.csr"
SRV_CRT="${OUT_DIR}/server.crt"
EXT_CFG="${OUT_DIR}/san.cnf"

if [[ ! -f "$CA_KEY" || ! -f "$CA_CRT" ]]; then
  echo "[1/3] Generating Intranet Root CA..."
  openssl genrsa -out "$CA_KEY" 4096
  openssl req -x509 -new -nodes -key "$CA_KEY" -sha256 -days 3650 \
    -subj "/C=CN/O=LabManager Intranet/CN=LabManager Local Root CA" \
    -out "$CA_CRT"
else
  echo "[1/3] Reusing existing Root CA at ${CA_CRT}"
fi

echo "[2/3] Generating Server Key & CSR for ${DOMAIN}..."
cat > "$EXT_CFG" <<EOF
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage = digitalSignature, nonRepudiation, keyEncipherment, dataEncipherment
subjectAltName = @alt_names

[alt_names]
DNS.1 = ${DOMAIN}
DNS.2 = localhost
IP.1 = 127.0.0.1
EOF

# 若参数是 IPv4 地址，则追加为 IP.2
if [[ "$DOMAIN" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "IP.2 = ${DOMAIN}" >> "$EXT_CFG"
fi

openssl genrsa -out "$SRV_KEY" 2048
openssl req -new -key "$SRV_KEY" \
  -subj "/C=CN/O=LabManager Intranet/CN=${DOMAIN}" \
  -out "$SRV_CSR"

echo "[3/3] Signing Server Certificate (valid 825 days)..."
openssl x509 -req -in "$SRV_CSR" -CA "$CA_CRT" -CAkey "$CA_KEY" -CAcreateserial \
  -out "$SRV_CRT" -days 825 -sha256 -extfile "$EXT_CFG"

rm -f "$SRV_CSR" "$EXT_CFG"
chmod 600 "$CA_KEY" "$SRV_KEY"
echo "HTTPS certificates ready in: ${OUT_DIR}"
echo "提示：可将 ${CA_CRT} 导入校内客户端/手机信任根证书，以消除浏览器自签告警并启用 H5 相机扫码。"
