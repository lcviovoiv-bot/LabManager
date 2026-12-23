#!/usr/bin/env python3
"""
LabManager V2.0 — 管理方离线 License 签发工具（RSA-2048，零第三方 Python 依赖，调用系统 openssl）.

用法示例：
  1. 生成管理方公私钥对：
     python3 deploy/scripts/sign-license.py keygen --out-dir ./keys
  2. 为指定宿主机指纹签发离线 License：
     python3 deploy/scripts/sign-license.py sign \
       --private-key ./keys/private.pem \
       --fingerprint /var/lib/labmanager/host-fingerprint.json \
       --instance "示例大学材料学院" \
       --max-groups 10 --max-users 300 \
       --valid-from 2026-12-23 --valid-until 2027-12-23 \
       --out ./labmanager.lic
"""

import argparse
import base64
import json
import secrets
import subprocess
import tempfile
from pathlib import Path


def _normalize_iso_end(date_str: str) -> str:
    s = date_str.strip()
    if "T" in s:
        return s
    return f"{s}T23:59:59+00:00"


def cmd_keygen(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    priv = out_dir / "private.pem"
    pub = out_dir / "public.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(priv)],
        check=True,
    )
    subprocess.run(["openssl", "rsa", "-pubout", "-in", str(priv), "-out", str(pub)], check=True)
    priv.chmod(0o600)
    print(f"Keypair generated:\n  Private: {priv}\n  Public : {pub}")


def cmd_sign(args: argparse.Namespace) -> None:
    fp = json.loads(Path(args.fingerprint).read_text(encoding="utf-8"))
    hardware_fp = {
        "dmiUuidHash": (fp.get("dmiUuidHash") or "").strip(),
        "nicMacHash": (fp.get("nicMacHash") or "").strip(),
        "diskUuidHash": (fp.get("diskUuidHash") or "").strip(),
    }
    license_id = args.license_id or f"LIC-{secrets.token_hex(4).upper()}"
    payload = {
        "licenseId": license_id,
        "institutionName": args.instance,
        "hardwareFingerprint": hardware_fp,
        "maxGroups": args.max_groups,
        "maxUsers": args.max_users,
        "modules": [m.strip() for m in args.modules.split(",") if m.strip()],
        "validFrom": args.valid_from,
        "expireAt": _normalize_iso_end(args.valid_until),
    }
    # Canonical JSON with sort_keys=True, matching LicenseService.canonical_payload_bytes()
    canonical_bytes = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        payload_file = Path(tmp) / "payload.json"
        sig_file = Path(tmp) / "payload.sig"
        payload_file.write_bytes(canonical_bytes)
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", args.private_key, "-out", str(sig_file), str(payload_file)],
            check=True,
        )
        signature_b64 = base64.b64encode(sig_file.read_bytes()).decode("ascii")

    lic_doc = {
        "payload": payload,
        "signature": signature_b64,
    }
    out_path = Path(args.out)
    out_path.write_text(json.dumps(lic_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"License signed and written to: {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="LabManager V2.0 Offline License Tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_kg = sub.add_parser("keygen", help="生成 RSA-2048 签发密钥对")
    p_kg.add_argument("--out-dir", required=True)
    p_kg.set_defaults(func=cmd_keygen)

    p_sign = sub.add_parser("sign", help="签发离线 License 文件")
    p_sign.add_argument("--private-key", required=True)
    p_sign.add_argument("--fingerprint", required=True)
    p_sign.add_argument("--instance", required=True)
    p_sign.add_argument("--license-id", default="")
    p_sign.add_argument("--max-groups", type=int, default=5)
    p_sign.add_argument("--max-users", type=int, default=200)
    p_sign.add_argument("--modules", default="M1,M3,M4,M5,M8,M10,M11,M12")
    p_sign.add_argument("--valid-from", required=True)
    p_sign.add_argument("--valid-until", required=True)
    p_sign.add_argument("--out", required=True)
    p_sign.set_defaults(func=cmd_sign)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
