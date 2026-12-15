"""Pure-Python offline executive document generator (.docx, .xlsx, .pptx, .pdf) for M.A.T.T.

Zero external packages, zero cloud APIs. Converts Markdown answers or structured text into
Office-compliant Word, Excel, PowerPoint, and vector PDF files saved in a safe export directory.
"""
from datetime import datetime, timezone
from html import escape as xml_escape
from pathlib import Path
import re
import textwrap
import uuid
import zipfile


VALID_FORMATS = ("pdf", "docx", "xlsx", "pptx")
SAFE_EXPORT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,120}\.(?:pdf|docx|xlsx|pptx)$")


def _clean_inline(text: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", str(text or ""))
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"__([^_]+)__", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    return " ".join(s.split())


def parse_markdown_blocks(markdown: str) -> list[tuple]:
    """Parse Markdown into structured blocks: (kind, payload)."""
    lines = str(markdown or "").replace("\r\n", "\n").split("\n")
    blocks: list[tuple] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("```"):
            code_lines = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            blocks.append(("code", "\n".join(code_lines)))
            continue
        if re.match(r"^#{1,3}\s+", stripped):
            lvl = len(stripped) - len(stripped.lstrip("#"))
            blocks.append((f"h{min(3, lvl)}", _clean_inline(stripped[lvl:].strip())))
            i += 1
            continue
        if "|" in stripped and i + 1 < n and re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", lines[i + 1].strip()):
            def split_row(raw_row: str) -> list[str]:
                inner = raw_row.strip().strip("|")
                return [_clean_inline(cell) for cell in inner.split("|")]
            rows = [split_row(stripped)]
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(split_row(lines[i]))
                i += 1
            blocks.append(("table", rows))
            continue
        if re.match(r"^(?:[-*+•]|\d+[.)])\s+", stripped):
            item = re.sub(r"^(?:[-*+•]|\d+[.)])\s+", "", stripped)
            blocks.append(("bullet", _clean_inline(item)))
            i += 1
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            i += 1
            continue
        para = [stripped]
        i += 1
        while i < n:
            nxt = lines[i].strip()
            if not nxt or nxt.startswith(("#", "```")) or re.match(r"^(?:[-*+•]|\d+[.)])\s+", nxt):
                break
            if "|" in nxt and i + 1 < n and re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", lines[i + 1].strip()):
                break
            para.append(nxt)
            i += 1
        blocks.append(("p", _clean_inline(" ".join(para))))
    return blocks or [("p", _clean_inline(markdown) or "Documento generado por M.A.T.T.")]


def _safe_slug(title: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", str(title or "documento")).strip("-").lower()[:40]
    return slug or "documento"


# ── 1. WORD (.docx) ──────────────────────────────────────────────────────────

def _docx_paragraph(text: str, *, style: str | None = None, bold: bool = False,
                    color: str | None = None, size_hp: int | None = None,
                    space_after: int = 120, shading: str | None = None,
                    indent_left: int = 0) -> str:
    ppr_parts = []
    if style:
        ppr_parts.append(f'<w:pStyle w:val="{style}"/>')
    ppr_parts.append(f'<w:spacing w:after="{space_after}"/>')
    if indent_left:
        ppr_parts.append(f'<w:ind w:left="{indent_left}"/>')
    if shading:
        ppr_parts.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{shading}"/>')
    rpr_parts = []
    if bold:
        rpr_parts.append("<w:b/>")
    if color:
        rpr_parts.append(f'<w:color w:val="{color}"/>')
    if size_hp:
        rpr_parts.append(f'<w:sz w:val="{size_hp}"/><w:szCs w:val="{size_hp}"/>')
    rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>" if rpr_parts else ""
    ppr = f"<w:pPr>{''.join(ppr_parts)}</w:pPr>"
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(text)}</w:t></w:r></w:p>'


def _docx_table(rows: list[list[str]]) -> str:
    cols = max((len(r) for r in rows), default=1)
    tbl_pr = (
        "<w:tblPr>"
        '<w:tblW w:w="5000" w:type="pct"/>'
        "<w:tblBorders>"
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="6" w:space="0" w:color="0F2940"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:left w:val="none"/><w:right w:val="none"/><w:insideV w:val="none"/>'
        "</w:tblBorders>"
        "</w:tblPr>"
    )
    out_rows = []
    for r_idx, row in enumerate(rows):
        is_head = r_idx == 0
        cells = []
        padded = row + [""] * (cols - len(row))
        for cell in padded[:cols]:
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="0F2940"/>' if is_head else (
                '<w:shd w:val="clear" w:color="auto" w:fill="F8FAFC"/>' if r_idx % 2 == 0 else ""
            )
            p = _docx_paragraph(
                cell,
                bold=is_head,
                color="FFFFFF" if is_head else "1E293B",
                size_hp=20,
                space_after=40,
            )
            cells.append(f"<w:tc><w:tcPr>{shd}</w:tcPr>{p}</w:tc>")
        out_rows.append(f"<w:tr>{''.join(cells)}</w:tr>")
    return f"<w:tbl>{tbl_pr}{''.join(out_rows)}</w:tbl>"


def build_docx(title: str, markdown: str, dest: Path, *, subtitle: str = "") -> Path:
    blocks = parse_markdown_blocks(markdown)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    date_label = datetime.now().strftime("%Y-%m-%d %H:%M")

    body_parts = [
        _docx_paragraph(title, bold=True, color="0F2940", size_hp=44, space_after=80),
        _docx_paragraph(
            subtitle or f"M.A.T.T. · Exportación local · {date_label}",
            color="64748B", size_hp=19, space_after=240,
        ),
    ]
    for kind, payload in blocks:
        if kind == "h1":
            body_parts.append(_docx_paragraph(payload, style="Heading1", bold=True, color="0F2940", size_hp=32, space_after=120))
        elif kind == "h2":
            body_parts.append(_docx_paragraph(payload, style="Heading2", bold=True, color="0E7490", size_hp=26, space_after=100))
        elif kind == "h3":
            body_parts.append(_docx_paragraph(payload, style="Heading3", bold=True, color="334155", size_hp=22, space_after=80))
        elif kind == "bullet":
            body_parts.append(_docx_paragraph(f"•  {payload}", color="1E293B", size_hp=21, space_after=70, indent_left=320))
        elif kind == "code":
            for code_line in payload.splitlines()[:80]:
                body_parts.append(_docx_paragraph(code_line or " ", color="0F172A", size_hp=18, space_after=20, shading="F1F5F9", indent_left=240))
        elif kind == "table":
            body_parts.append(_docx_table(payload))
            body_parts.append(_docx_paragraph("", space_after=100))
        else:
            body_parts.append(_docx_paragraph(payload, color="1E293B", size_hp=21, space_after=130))

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}"
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'
        "</w:body></w:document>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
        '<w:sz w:val="21"/><w:color w:val="1E293B"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="22"/></w:rPr></w:style>'
        "</w:styles>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        "</Relationships>"
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{xml_escape(title)}</dc:title>"
        "<dc:creator>M.A.T.T.</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:created>'
        "</cp:coreProperties>"
    )
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/_rels/document.xml.rels", doc_rels)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/document.xml", doc_xml)
    return dest


# ── 2. EXCEL (.xlsx) ─────────────────────────────────────────────────────────

def _col_letter(idx_1based: int) -> str:
    res = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _try_float(text: str) -> float | None:
    cleaned = str(text or "").strip().replace("€", "").replace("$", "").replace("%", "").strip()
    if not cleaned or not re.fullmatch(r"-?\d+(?:[.,]\d+)?", cleaned):
        return None
    try:
        return float(cleaned.replace(",", "."))
    except ValueError:
        return None


def build_xlsx(title: str, markdown: str, dest: Path, **_kwargs) -> Path:
    blocks = parse_markdown_blocks(markdown)
    sheets: list[tuple[str, list[list[str]]]] = []
    current_heading = "Datos"
    for kind, payload in blocks:
        if kind in ("h1", "h2", "h3"):
            current_heading = re.sub(r"[:\\/?*\[\]]", "", payload)[:28] or "Datos"
        elif kind == "table" and payload:
            name = current_heading if not any(s[0] == current_heading for s in sheets) else f"Tabla {len(sheets) + 1}"
            sheets.append((name[:31], payload))

    if not sheets:
        rows = [["Sección", "Contenido"]]
        sec = title[:48]
        for kind, payload in blocks:
            if kind in ("h1", "h2", "h3"):
                sec = payload[:60]
            elif kind in ("p", "bullet", "code"):
                rows.append([sec, payload[:1000]])
        sheets.append(("Resumen", rows))

    shared_strings: list[str] = []
    ss_index: dict[str, int] = {}

    def sst(text: str) -> int:
        val = str(text or "")
        if val not in ss_index:
            ss_index[val] = len(shared_strings)
            shared_strings.append(val)
        return ss_index[val]

    sheet_xmls = []
    for _sname, rows in sheets:
        max_cols = max((len(r) for r in rows), default=1)
        widths = [12] * max_cols
        xml_rows = []
        numeric_cols = set()
        for r_i, row in enumerate(rows, 1):
            padded = row + [""] * (max_cols - len(row))
            cells = []
            for c_i, val in enumerate(padded[:max_cols], 1):
                widths[c_i - 1] = min(64, max(widths[c_i - 1], len(str(val)) + 4))
                ref = f"{_col_letter(c_i)}{r_i}"
                style_id = "1" if r_i == 1 else "0"
                num = None if r_i == 1 else _try_float(val)
                if num is not None:
                    numeric_cols.add(c_i)
                    cells.append(f'<c r="{ref}" s="{style_id}"><v>{num}</v></c>')
                else:
                    idx = sst(val)
                    cells.append(f'<c r="{ref}" t="s" s="{style_id}"><v>{idx}</v></c>')
            xml_rows.append(f'<row r="{r_i}">{"".join(cells)}</row>')

        # Append real SUM row if there are >=2 data rows and numeric columns
        if len(rows) >= 3 and numeric_cols:
            sum_r = len(rows) + 1
            cells = []
            for c_i in range(1, max_cols + 1):
                ref = f"{_col_letter(c_i)}{sum_r}"
                if c_i == 1 and 1 not in numeric_cols:
                    cells.append(f'<c r="{ref}" t="s" s="2"><v>{sst("Total")}</v></c>')
                elif c_i in numeric_cols:
                    col = _col_letter(c_i)
                    cells.append(f'<c r="{ref}" s="2"><f>SUM({col}2:{col}{len(rows)})</f></c>')
                else:
                    cells.append(f'<c r="{ref}" s="2"/>')
            xml_rows.append(f'<row r="{sum_r}">{"".join(cells)}</row>')

        cols_xml = "".join(
            f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
            for i, w in enumerate(widths, 1)
        )
        sheet_xmls.append(
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<cols>{cols_xml}</cols>"
            f"<sheetData>{''.join(xml_rows)}</sheetData>"
            "</worksheet>"
        )

    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(shared_strings)}" uniqueCount="{len(shared_strings)}">'
        + "".join(f'<si><t xml:space="preserve">{xml_escape(s)}</t></si>' for s in shared_strings)
        + "</sst>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="3">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF0F2940"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF0F2940"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE2F2F7"/></patternFill></fill>'
        '</fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )
    wb_sheets = "".join(
        f'<sheet name="{xml_escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
        for i, (name, _) in enumerate(sheets, 1)
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{wb_sheets}</sheets></workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        + f'<Relationship Id="rId{len(sheets) + 2}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        + "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        + "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/sharedStrings.xml", ss_xml)
        for i, sxml in enumerate(sheet_xmls, 1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", sxml)
    return dest


# ── 3. POWERPOINT (.pptx) ────────────────────────────────────────────────────

def _pptx_textbox(sp_id: int, name: str, x: int, y: int, cx: int, cy: int,
                  paragraphs: list[tuple[str, int, str, bool]]) -> str:
    p_xml = []
    for text, size_hundredths, hex_color, bold in paragraphs:
        b_attr = ' b="1"' if bold else ""
        p_xml.append(
            "<a:p><a:pPr><a:spcAft><a:spcPts val=\"800\"/></a:spcAft></a:pPr>"
            f'<a:r><a:rPr lang="es-ES" sz="{size_hundredths}"{b_attr} dirty="0">'
            f'<a:solidFill><a:srgbClr val="{hex_color}"/></a:solidFill>'
            '<a:latin typeface="Calibri"/>'
            f"</a:rPr><a:t>{xml_escape(text)}</a:t></a:r></a:p>"
        )
    return (
        "<p:sp>"
        f'<p:nvSpPr><p:cNvPr id="{sp_id}" name="{xml_escape(name)}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        "<p:spPr>"
        f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
        "</p:spPr>"
        f'<p:txBody><a:bodyPr wrap="square" rtlCol="0"/><a:lstStyle/>{"".join(p_xml)}</p:txBody>'
        "</p:sp>"
    )


def _pptx_slide_xml(title: str, lines: list[str], *, is_cover: bool = False, footer: str = "") -> str:
    shapes = [
        # Thin cyan accent rule
        "<p:sp>"
        '<p:nvSpPr><p:cNvPr id="2" name="AccentBar"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="762000" y="' + ("2500000" if is_cover else "1320000") + '"/><a:ext cx="1200000" cy="45000"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '<a:solidFill><a:srgbClr val="67E3F4"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr>'
        "</p:sp>"
    ]
    if is_cover:
        shapes.append(_pptx_textbox(3, "CoverTitle", 762000, 2750000, 10600000, 1600000, [(title, 4000, "EBF2F6", True)]))
        if lines:
            shapes.append(_pptx_textbox(4, "CoverSub", 762000, 4450000, 10600000, 1000000, [(ln, 1800, "98A9B8", False) for ln in lines[:3]]))
    else:
        shapes.append(_pptx_textbox(3, "SlideTitle", 762000, 520000, 10600000, 720000, [(title, 2800, "EBF2F6", True)]))
        body_paras = [(ln, 1750, "D6E4EE", False) for ln in lines[:8]]
        shapes.append(_pptx_textbox(4, "SlideBody", 762000, 1620000, 10600000, 4500000, body_paras))
    if footer:
        shapes.append(_pptx_textbox(5, "Footer", 762000, 6250000, 10600000, 360000, [(footer, 1100, "7D90A1", False)]))

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:cSld>"
        '<p:bg><p:bgPr><a:solidFill><a:srgbClr val="0B1118"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        + "".join(shapes)
        + "</p:spTree></p:cSld></p:sld>"
    )


def build_pptx(title: str, markdown: str, dest: Path, *, subtitle: str = "") -> Path:
    blocks = parse_markdown_blocks(markdown)
    date_label = datetime.now().strftime("%Y-%m-%d")
    sections: list[tuple[str, list[str]]] = []
    cur_title = title
    cur_lines: list[str] = []

    def flush():
        nonlocal cur_lines
        if cur_lines:
            for chunk_start in range(0, len(cur_lines), 6):
                sections.append((cur_title, cur_lines[chunk_start : chunk_start + 6]))
            cur_lines = []

    for kind, payload in blocks:
        if kind in ("h1", "h2"):
            flush()
            cur_title = payload[:80]
        elif kind == "h3":
            cur_lines.append(f"▸ {payload[:140]}")
        elif kind == "bullet":
            cur_lines.append(f"• {payload[:180]}")
        elif kind == "table":
            for row in payload[:6]:
                cur_lines.append(" · ".join(c[:48] for c in row))
        elif kind == "code":
            cur_lines.append(payload.splitlines()[0][:140] if payload else "")
        else:
            cur_lines.append(payload[:220])
    flush()
    if not sections:
        sections.append((title, ["Resumen generado localmente por M.A.T.T."]))

    slide_xmls = [
        _pptx_slide_xml(
            title[:90],
            [subtitle or "Presentación ejecutiva · M.A.T.T.", date_label],
            is_cover=True,
            footer="M.A.T.T. · Generación local offline",
        )
    ]
    for idx, (stitle, slines) in enumerate(sections[:24], 2):
        slide_xmls.append(
            _pptx_slide_xml(stitle, slines, is_cover=False, footer=f"M.A.T.T.  ·  {idx} / {min(25, len(sections) + 1)}")
        )

    sld_ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(1, len(slide_xmls) + 1))
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f"<p:sldIdLst>{sld_ids}</p:sldIdLst>"
        '<p:sldSz cx="12192000" cy="6858000"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>'
            for i in range(1, len(slide_xmls) + 1)
        )
        + "</Relationships>"
    )
    slide_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        "</Relationships>"
    )
    master_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld>'
        '<p:clrMap bg1="dk1" tx1="lt1" bg2="dk2" tx2="lt2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
    )
    master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        "</Relationships>"
    )
    layout_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld></p:sldLayout>'
    )
    layout_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        "</Relationships>"
    )
    theme_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="MATT">'
        '<a:themeElements><a:clrScheme name="MATT">'
        '<a:dk1><a:srgbClr val="0B1118"/></a:dk1><a:lt1><a:srgbClr val="EBF2F6"/></a:lt1>'
        '<a:dk2><a:srgbClr val="161F2B"/></a:dk2><a:lt2><a:srgbClr val="98A9B8"/></a:lt2>'
        '<a:accent1><a:srgbClr val="67E3F4"/></a:accent1><a:accent2><a:srgbClr val="4CC38A"/></a:accent2>'
        '<a:accent3><a:srgbClr val="E5A95C"/></a:accent3><a:accent4><a:srgbClr val="E55B5B"/></a:accent4>'
        '<a:accent5><a:srgbClr val="38BDF8"/></a:accent5><a:accent6><a:srgbClr val="818CF8"/></a:accent6>'
        '<a:hlink><a:srgbClr val="67E3F4"/></a:hlink><a:folHlink><a:srgbClr val="98A9B8"/></a:folHlink>'
        '</a:clrScheme>'
        '<a:fontScheme name="MATT"><a:majorFont><a:latin typeface="Calibri"/></a:majorFont><a:minorFont><a:latin typeface="Calibri"/></a:minorFont></a:fontScheme>'
        '<a:fmtScheme name="MATT"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
        "</a:themeElements></a:theme>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        + "".join(
            f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            for i in range(1, len(slide_xmls) + 1)
        )
        + "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slideMasters/slideMaster1.xml", master_xml)
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", master_rels)
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", layout_xml)
        zf.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", layout_rels)
        zf.writestr("ppt/theme/theme1.xml", theme_xml)
        for i, sxml in enumerate(slide_xmls, 1):
            zf.writestr(f"ppt/slides/slide{i}.xml", sxml)
            zf.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", slide_rels)
    return dest


# ── 4. VECTOR PDF (.pdf) ─────────────────────────────────────────────────────

def _pdf_escape_winansi(text: str) -> bytes:
    raw = str(text or "").encode("cp1252", errors="replace")
    out = bytearray()
    for b in raw:
        if b in (ord("\\"), ord("("), ord(")")):
            out.append(ord("\\"))
        out.append(b)
    return bytes(out)


def build_pdf(title: str, markdown: str, dest: Path, *, subtitle: str = "") -> Path:
    blocks = parse_markdown_blocks(markdown)
    page_w, page_h = 595.28, 841.89
    margin_x = 50.0
    date_label = datetime.now().strftime("%Y-%m-%d %H:%M")

    pages: list[list[bytes]] = []
    cur: list[bytes] = []
    y = page_h - 60.0

    def draw_text(x: float, yy: float, text: str, font: str = "F1", size: float = 10.5, rgb=(0.12, 0.16, 0.23)):
        r, g, b = rgb
        escaped = _pdf_escape_winansi(text)
        cur.append(f"BT /{font} {size:.1f} Tf {r:.2f} {g:.2f} {b:.2f} rg {x:.1f} {yy:.1f} Td (".encode("ascii") + escaped + b") Tj ET")

    def new_page():
        nonlocal cur, y
        if cur:
            pages.append(cur)
        cur = []
        y = page_h - 56.0

    def ensure_space(needed: float):
        if y - needed < 56.0:
            new_page()

    # Cover header banner on page 1
    cur.append(f"0.06 0.16 0.25 rg 0 {page_h - 92:.1f} {page_w:.1f} 92 re f".encode("ascii"))
    cur.append(f"0.40 0.89 0.96 rg {margin_x:.1f} {page_h - 92:.1f} 90 3 re f".encode("ascii"))
    draw_text(margin_x, page_h - 46, title[:72], font="F2", size=18.0, rgb=(0.94, 0.96, 0.98))
    draw_text(margin_x, page_h - 68, (subtitle or f"M.A.T.T. · Exportación local · {date_label}")[:96], font="F1", size=9.5, rgb=(0.65, 0.78, 0.86))
    y = page_h - 118.0

    for kind, payload in blocks:
        if kind in ("h1", "h2", "h3"):
            sz = 14.0 if kind == "h1" else 12.0 if kind == "h2" else 11.0
            rgb = (0.06, 0.16, 0.25) if kind == "h1" else (0.05, 0.45, 0.56)
            y -= 6.0
            for ln in textwrap.wrap(payload, width=68) or [""]:
                ensure_space(sz + 8)
                draw_text(margin_x, y, ln, font="F2", size=sz, rgb=rgb)
                y -= sz + 5.0
        elif kind == "bullet":
            wrapped = textwrap.wrap(payload, width=80) or [""]
            for idx, ln in enumerate(wrapped):
                ensure_space(15.0)
                prefix = "•  " if idx == 0 else "   "
                draw_text(margin_x + 10, y, prefix + ln, font="F1", size=10.2)
                y -= 14.5
        elif kind == "code":
            for ln in payload.splitlines()[:60]:
                ensure_space(13.0)
                cur.append(f"0.94 0.96 0.98 rg {margin_x:.1f} {y - 3:.1f} {page_w - 2 * margin_x:.1f} 13 re f".encode("ascii"))
                draw_text(margin_x + 6, y, ln[:88], font="F3", size=8.8, rgb=(0.10, 0.15, 0.22))
                y -= 13.0
            y -= 4.0
        elif kind == "table":
            for r_i, row in enumerate(payload[:40]):
                line_txt = "  |  ".join(c[:32] for c in row)
                ensure_space(16.0)
                if r_i == 0:
                    cur.append(f"0.06 0.16 0.25 rg {margin_x:.1f} {y - 3.5:.1f} {page_w - 2 * margin_x:.1f} 15 re f".encode("ascii"))
                    draw_text(margin_x + 5, y, line_txt[:92], font="F2", size=9.2, rgb=(1.0, 1.0, 1.0))
                else:
                    if r_i % 2 == 0:
                        cur.append(f"0.96 0.97 0.99 rg {margin_x:.1f} {y - 3.5:.1f} {page_w - 2 * margin_x:.1f} 14.5 re f".encode("ascii"))
                    draw_text(margin_x + 5, y, line_txt[:94], font="F1", size=9.0, rgb=(0.15, 0.20, 0.28))
                y -= 15.0
            y -= 6.0
        else:
            for ln in textwrap.wrap(payload, width=84) or [""]:
                ensure_space(15.0)
                draw_text(margin_x, y, ln, font="F1", size=10.4)
                y -= 14.8
            y -= 5.0

    if cur:
        pages.append(cur)

    # Add crisp footer + page numbers to every page
    total_pages = len(pages)
    for idx, ops in enumerate(pages, 1):
        ops.append(f"0.85 0.89 0.93 RG 0.5 w {margin_x:.1f} 38 m {page_w - margin_x:.1f} 38 l S".encode("ascii"))
        foot = _pdf_escape_winansi(f"M.A.T.T. · Página {idx} de {total_pages}")
        ops.append(b"BT /F1 8.5 Tf 0.45 0.52 0.60 rg 50.0 24.0 Td (" + foot + b") Tj ET")

    # Assemble valid PDF 1.4 object table
    objects: list[bytes] = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    # Placeholder for Pages object (index 1 -> obj 2)
    objects.append(b"")
    # Fonts: obj 3 (F1), obj 4 (F2), obj 5 (F3)
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")

    page_obj_nums = []
    for ops in pages:
        stream = b"\n".join(ops) + b"\n"
        content_num = len(objects) + 1
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream")
        page_num = len(objects) + 1
        page_obj_nums.append(page_num)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> /Contents {content_num} 0 R >>".encode("ascii")
        )

    kids = " ".join(f"{n} 0 R" for n in page_obj_nums)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_nums)} >>".encode("ascii")

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj_id, obj_bytes in enumerate(objects, 1):
        offsets.append(len(buf))
        buf.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        buf.extend(obj_bytes)
        buf.extend(b"\nendobj\n")

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    dest.write_bytes(bytes(buf))
    return dest


def export_document(export_dir: Path, *, fmt: str, title: str, content: str, subtitle: str = "") -> dict:
    """Export Markdown content into .pdf, .docx, .xlsx, or .pptx inside export_dir."""
    clean_fmt = str(fmt or "").strip().lower().lstrip(".")
    if clean_fmt == "word":
        clean_fmt = "docx"
    elif clean_fmt == "excel":
        clean_fmt = "xlsx"
    elif clean_fmt in ("powerpoint", "ppt", "presentacion"):
        clean_fmt = "pptx"
    if clean_fmt not in VALID_FORMATS:
        raise ValueError(f"Unsupported format: {fmt}. Use pdf, docx, xlsx, or pptx.")
    clean_title = " ".join(str(title or "Documento M.A.T.T.").split())[:96] or "Documento M.A.T.T."
    clean_body = str(content or "").strip()
    if not clean_body:
        raise ValueError("Cannot export empty content.")

    export_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{_safe_slug(clean_title)}-{uuid.uuid4().hex[:8]}.{clean_fmt}"
    dest = export_dir / filename
    builders = {"docx": build_docx, "xlsx": build_xlsx, "pptx": build_pptx, "pdf": build_pdf}
    builders[clean_fmt](clean_title, clean_body, dest, subtitle=subtitle)
    return {
        "ok": True,
        "format": clean_fmt,
        "name": filename,
        "url": f"/v1/exports/{filename}",
        "size_bytes": dest.stat().st_size,
        "title": clean_title,
    }
