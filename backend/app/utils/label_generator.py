"""可打印试剂瓶身标签 SVG 生成器（V2.0 第 4.9 节）."""

from html import escape


def render_batch_label_svg(
    batch_code: str,
    material_name: str,
    cas_no: str,
    expire_date: str,
    location: str,
    hazard_level: int = 0,
) -> str:
    """生成 60mm x 35mm 可打印容器标签 SVG（含危化品色标与批次二维码标识）."""
    badge_color = "#dc2626" if hazard_level >= 2 else ("#d97706" if hazard_level == 1 else "#0284c7")
    badge_text = "管控试剂" if hazard_level >= 2 else ("危化品" if hazard_level == 1 else "普通耗材")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="360" height="210" viewBox="0 0 360 210">
  <rect x="2" y="2" width="356" height="206" rx="8" fill="#ffffff" stroke="#0f172a" stroke-width="2"/>
  <rect x="2" y="2" width="356" height="34" rx="6" fill="{badge_color}"/>
  <text x="14" y="24" font-family="sans-serif" font-size="15" font-weight="bold" fill="#ffffff">LabManager · {escape(badge_text)}</text>
  <text x="14" y="64" font-family="sans-serif" font-size="16" font-weight="bold" fill="#0f172a">{escape(material_name)}</text>
  <text x="14" y="90" font-family="monospace" font-size="13" fill="#334155">CAS: {escape(cas_no or '-')}</text>
  <text x="14" y="114" font-family="monospace" font-size="13" fill="#334155">批次: {escape(batch_code)}</text>
  <text x="14" y="138" font-family="sans-serif" font-size="13" fill="#334155">有效期: {escape(expire_date)}</text>
  <text x="14" y="162" font-family="sans-serif" font-size="13" fill="#334155">库位: {escape(location or '-')}</text>
  <rect x="256" y="56" width="88" height="88" fill="#f8fafc" stroke="#0f172a" stroke-width="1.5"/>
  <text x="300" y="104" text-anchor="middle" font-family="monospace" font-size="10" fill="#0f172a">QR:{escape(batch_code[-6:])}</text>
  <text x="300" y="162" text-anchor="middle" font-family="monospace" font-size="10" fill="#64748b">扫码即时领用</text>
</svg>
"""
