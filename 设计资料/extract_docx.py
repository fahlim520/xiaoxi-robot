# -*- coding: utf-8 -*-
"""Extract the full text of the design-plan DOCX, including tables."""
import sys
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

SRC = "陪伴机器人小熙-应用设计方案-v2.docx"
OUT = "design_plan_text.txt"


def iter_block_items(parent):
    from docx.oxml.ns import qn

    body = parent.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, parent)
        elif child.tag == qn("w:tbl"):
            yield Table(child, parent)


def main():
    doc = Document(SRC)
    lines = []
    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            style = block.style.name if block.style is not None else ""
            if not text:
                continue
            if style.lower().startswith(("heading", "title")):
                lines.append(f"\n[{style}] {text}")
            else:
                lines.append(text)
        else:
            lines.append("\n<TABLE>")
            for row in block.rows:
                cells = []
                for cell in row.cells:
                    cells.append(" ".join(cell.text.split()))
                lines.append(" | ".join(cells))
            lines.append("</TABLE>\n")
    header = "\n".join(
        f"[HEADER] {p.text.strip()}" for p in doc.sections[0].header.paragraphs if p.text.strip()
    )
    footer = "\n".join(
        f"[FOOTER] {p.text.strip()}" for p in doc.sections[0].footer.paragraphs if p.text.strip()
    )
    content = "\n".join(lines)
    if header:
        content = header + "\n" + content
    if footer:
        content += "\n" + footer
    with open(OUT, "w", encoding="utf-8-sig") as f:
        f.write(content)
    print(f"paragraphs={len(doc.paragraphs)} tables={len(doc.tables)} chars={len(content)}")


if __name__ == "__main__":
    sys.exit(main())
