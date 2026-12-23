#!/usr/bin/env python3
"""Minimal Markdown -> DOCX converter for LabManager docs (python-docx).

Supports: # .. #### headings, paragraphs, **bold**, `code`, - / 1. lists (2 levels),
pipe tables, ``` code blocks, > quotes, --- page breaks. Inserts TOC field + page-number footer.
Usage: python3 md2docx.py input.md output.docx
"""
import re
import sys

from docx import Document
from docx.enum.text import WD_BREAK, WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Cm

CN_FONT = "微软雅黑"
CN_FONT_ALT = "PingFang SC"
MONO = "Menlo"


def set_run_font(run, name=CN_FONT, east=CN_FONT, size=None, bold=None, italic=None, color=None):
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), east)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def style_fonts(doc):
    for sname in ["Normal", "Heading 1", "Heading 2", "Heading 3", "Heading 4",
                  "List Bullet", "List Bullet 2", "List Number", "List Number 2"]:
        try:
            st = doc.styles[sname]
        except KeyError:
            continue
        st.font.name = CN_FONT
        rpr = st.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.insert(0, rfonts)
        for a in ("w:ascii", "w:hAnsi", "w:eastAsia"):
            rfonts.set(qn(a), CN_FONT)
        # remove theme fonts that override explicit ones
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme"):
            if rfonts.get(qn(a)) is not None:
                del rfonts.attrib[qn(a)]
    doc.styles["Normal"].font.size = Pt(10.5)
    sizes = {"Heading 1": 18, "Heading 2": 15, "Heading 3": 13, "Heading 4": 11.5}
    for k, v in sizes.items():
        doc.styles[k].font.size = Pt(v)
        doc.styles[k].font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)


INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")


def add_inline(par, text, base_bold=False, italic=False, size=None):
    for part in INLINE_RE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            r = par.add_run(part[2:-2])
            set_run_font(r, bold=True, italic=italic, size=size)
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            r = par.add_run(part[1:-1])
            set_run_font(r, name=MONO, east=CN_FONT, bold=base_bold, italic=italic,
                         size=size or 9.5, color="9C2B2B")
        else:
            r = par.add_run(part)
            set_run_font(r, bold=base_bold, italic=italic, size=size)


def shade(element_pr, fill):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    element_pr.append(shd)


def set_table_borders(table):
    tbl = table._tbl
    tblPr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "8A94A6")
        borders.append(el)
    tblPr.append(borders)


def parse_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells = re.split(r"(?<!\\)\|", s)
    return [c.strip().replace("\\|", "|") for c in cells]


def add_table(doc, rows):
    header = rows[0]
    body = [r for r in rows[2:]] if len(rows) > 1 and re.match(r"^[\s:\-|]+$", "|".join(rows[1])) else rows[1:]
    ncol = len(header)
    table = doc.add_table(rows=1 + len(body), cols=ncol)
    set_table_borders(table)
    for i, txt in enumerate(header):
        cell = table.rows[0].cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        add_inline(p, txt, base_bold=True, size=9.5)
        shade(cell._tc.get_or_add_tcPr(), "E7EBF0")
    for ri, row in enumerate(body, start=1):
        for ci in range(ncol):
            txt = row[ci] if ci < len(row) else ""
            cell = table.rows[ri].cells[ci]
            cell.text = ""
            parts = txt.split("<br>")
            p = cell.paragraphs[0]
            add_inline(p, parts[0], size=9.5)
            for extra in parts[1:]:
                p2 = cell.add_paragraph()
                add_inline(p2, extra, size=9.5)
    doc.add_paragraph()


def add_code(doc, lines):
    for ln in lines or [""]:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.left_indent = Cm(0.4)
        shade(p._p.get_or_add_pPr(), "F2F4F7")
        r = p.add_run(ln if ln else " ")
        set_run_font(r, name=MONO, east=CN_FONT, size=9)
    doc.add_paragraph()


def add_field(par, instr):
    r = par.add_run()
    fc = OxmlElement("w:fldChar"); fc.set(qn("w:fldCharType"), "begin"); r._r.append(fc)
    r2 = par.add_run()
    it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = instr; r2._r.append(it)
    r3 = par.add_run()
    fc2 = OxmlElement("w:fldChar"); fc2.set(qn("w:fldCharType"), "separate"); r3._r.append(fc2)
    r4 = par.add_run("（右键此处 →「更新域」生成目录）" if instr.startswith("TOC") else "1")
    set_run_font(r4)
    r5 = par.add_run()
    fc3 = OxmlElement("w:fldChar"); fc3.set(qn("w:fldCharType"), "end"); r5._r.append(fc3)


def setup_doc():
    doc = Document()
    style_fonts(doc)
    sec = doc.sections[0]
    sec.left_margin = sec.right_margin = Cm(2.2)
    sec.top_margin = sec.bottom_margin = Cm(2.2)
    fp = sec.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = fp.add_run("第 "); set_run_font(r, size=9)
    add_field(fp, "PAGE")
    r = fp.add_run(" 页"); set_run_font(r, size=9)
    return doc


def insert_toc(doc):
    p = doc.add_paragraph()
    r = p.add_run("目录"); set_run_font(r, size=16, bold=True)
    p = doc.add_paragraph()
    add_field(p, 'TOC \\o "1-3" \\h \\z \\u')
    p = doc.add_paragraph()
    r = p.add_run("提示：打开文档后，右键目录区域选择「更新域 → 更新整个目录」以生成正确页码。")
    set_run_font(r, size=9, italic=True, color="6B7280")
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def convert(md_path, out_path):
    with open(md_path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    doc = setup_doc()
    toc_done = False
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        s = line.rstrip()
        if s.strip() == "[TOC]":
            insert_toc(doc); toc_done = True; i += 1; continue
        if s.startswith("```"):
            buf = []
            i += 1
            while i < n and not lines[i].startswith("```"):
                buf.append(lines[i]); i += 1
            i += 1
            add_code(doc, buf)
            continue
        if s.strip() == "---":
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
            i += 1; continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            level = len(m.group(1))
            if level == 1 and m.group(2).startswith("TITLE:"):
                p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p.add_run(m.group(2)[6:].strip()); set_run_font(r, size=24, bold=True, color="1F3A5F")
            else:
                h = doc.add_heading(level=level)
                add_inline(h, m.group(2))
            i += 1; continue
        if s.lstrip().startswith("|"):
            rows = []
            while i < n and lines[i].lstrip().startswith("|"):
                rows.append(parse_row(lines[i])); i += 1
            add_table(doc, rows)
            continue
        if s.startswith(">"):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.6)
            add_inline(p, s.lstrip("> ").strip(), italic=True)
            i += 1; continue
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", s)
        if m:
            indent = len(m.group(1).replace("\t", "    "))
            lvl2 = indent >= 2
            numbered = m.group(2)[0].isdigit()
            style = ("List Number" if numbered else "List Bullet") + (" 2" if lvl2 else "")
            try:
                p = doc.add_paragraph(style=style)
            except KeyError:
                p = doc.add_paragraph()
            add_inline(p, m.group(3))
            i += 1; continue
        if not s.strip():
            i += 1; continue
        p = doc.add_paragraph()
        add_inline(p, s.strip())
        i += 1
    if not toc_done:
        pass
    doc.save(out_path)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__); sys.exit(1)
    convert(sys.argv[1], sys.argv[2])
    print("written", sys.argv[2])
