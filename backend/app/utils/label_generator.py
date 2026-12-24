"""可打印试剂瓶身标签 SVG 生成器（V2.0 第 4.9 节，含真实可扫码 QR 矩阵）."""

from html import escape

import qrcode
from qrcode.constants import ERROR_CORRECT_M


def _render_qr_path(payload: str, x: float, y: float, size: float) -> str:
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    n = len(matrix)
    module = size / n
    parts: list[str] = []
    for r_idx, row in enumerate(matrix):
        for c_idx, dark in enumerate(row):
            if dark:
                px = x + c_idx * module
                py = y + r_idx * module
                parts.append(f"M{px:.2f},{py:.2f}h{module:.3f}v{module:.3f}h-{module:.3f}z")
    return "".join(parts)


def render_batch_label_svg(
    batch_code: str,
    material_name: str,
    cas_no: str,
    expire_date: str,
    location: str,
    hazard_level: int = 0,
) -> str:
    """生成 60mm x 35mm 可打印容器标签 SVG（含危化品色标与真实可扫码 QR 二维码）."""
    badge_color = "#dc2626" if hazard_level >= 2 else ("#d97706" if hazard_level == 1 else "#0284c7")
    badge_text = "管控试剂" if hazard_level >= 2 else ("危化品" if hazard_level == 1 else "普通耗材")

    payload = escape(batch_code, quote=True)
    qr_size = 92.0
    qr_x, qr_y = 254.0, 52.0
    qr_path = _render_qr_path(batch_code, qr_x + 4, qr_y + 4, qr_size - 8)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="360" height="210" viewBox="0 0 360 210" data-batch-code="{payload}">
  <rect x="2" y="2" width="356" height="206" rx="8" fill="#ffffff" stroke="#0f172a" stroke-width="2"/>
  <rect x="2" y="2" width="356" height="34" rx="6" fill="{badge_color}"/>
  <text x="14" y="24" font-family="sans-serif" font-size="15" font-weight="bold" fill="#ffffff">LabManager · {escape(badge_text)}</text>
  <text x="14" y="64" font-family="sans-serif" font-size="15" font-weight="bold" fill="#0f172a">{escape(material_name)}</text>
  <text x="14" y="90" font-family="monospace" font-size="12" fill="#334155">CAS: {escape(cas_no or '-')}</text>
  <text x="14" y="114" font-family="monospace" font-size="11" fill="#334155">批次: {escape(batch_code)}</text>
  <text x="14" y="138" font-family="sans-serif" font-size="13" fill="#334155">有效期: {escape(expire_date)}</text>
  <text x="14" y="162" font-family="sans-serif" font-size="13" fill="#334155">库位: {escape(location or '-')}</text>
  <rect x="{qr_x}" y="{qr_y}" width="{qr_size}" height="{qr_size}" fill="#ffffff" stroke="#0f172a" stroke-width="1.5"/>
  <path d="{qr_path}" fill="#0f172a"/>
  <text x="300" y="162" text-anchor="middle" font-family="monospace" font-size="10" fill="#64748b">扫码即时领用</text>
</svg>
"""
