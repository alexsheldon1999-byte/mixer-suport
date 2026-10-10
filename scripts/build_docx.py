"""Собирает пользовательскую инструкцию (docs/GUIDE.md) в один Word-файл.

    python scripts/build_docx.py

Запускать после правок документации или пересъёмки скринов
(scripts/capture_ui.py). Поддерживает подмножество Markdown, которое реально
используется в docs/: заголовки, таблицы, списки, цитаты, код-блоки, картинки.
"""
from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
OUT = DOCS / "Инструкция.docx"

# Технические доки (ARCHITECTURE/BOTS/PANEL/OPERATIONS/PLAN) остаются в репозитории
# для разработчиков; в Word идёт только инструкция для пользователей.
SOURCES = ["GUIDE.md"]

MAX_IMG_WIDTH = Cm(16)
SCREEN_SCALE = 2  # скрины сняты с device_scale_factor=2
MONO = "Consolas"

LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
INLINE = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`")
IMAGE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
HEADING = re.compile(r"^(#{1,4})\s+(.*)$")
BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
NUMBERED = re.compile(r"^\s*\d+\.\s+(.*)$")


def add_runs(paragraph, text: str) -> None:
    """Инлайн-разметка: **жирный**, `код`, ссылки схлопываются в текст."""
    text = LINK.sub(r"\1", text)
    pos = 0
    for m in INLINE.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos : m.start()])
        if m.group(1) is not None:
            paragraph.add_run(m.group(1)).bold = True
        else:
            run = paragraph.add_run(m.group(2))
            run.font.name = MONO
            run.font.size = Pt(9.5)
        pos = m.end()
    paragraph.add_run(text[pos:])


def add_code(doc, lines: list[str]) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.4)
    p.paragraph_format.space_after = Pt(10)
    run = p.add_run("\n".join(lines))
    run.font.name = MONO
    run.font.size = Pt(8.5)
    run.font.color.rgb = RGBColor(0x33, 0x33, 0x44)


def add_table(doc, rows: list[list[str]]) -> None:
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, cell_text in enumerate(row):
            cell = table.cell(r, c)
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            add_runs(p, cell_text)
            if r == 0:
                for run in p.runs:
                    run.bold = True
    doc.add_paragraph()


def png_width_px(path: Path) -> int | None:
    """Ширина PNG из заголовка — чтобы кнопки не растягивались на всю страницу."""
    with path.open("rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">I", head[16:20])[0]


def add_image(doc, path: Path, caption: str) -> None:
    if not path.exists():
        print(f"  ! нет картинки: {path}")
        return
    px = png_width_px(path)
    # 96 dpi: 1 css-пиксель = 2.54/96 см. Мелкие кропы вставляем в натуральную
    # величину, широкие — по ширине полосы набора.
    width = MAX_IMG_WIDTH if not px else min(Cm(px / SCREEN_SCALE * 2.54 / 96), MAX_IMG_WIDTH)
    doc.add_picture(str(path), width=width)
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    if caption:
        cap = doc.add_paragraph(caption)
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = cap.runs[0]
        run.italic = True
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)


def add_placeholder(doc, text: str) -> None:
    """Место под скрин, который нельзя снять автоматически (Telegram, Discord,
    Google-таблица) — заметная плашка с описанием нужного кадра."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p = doc.add_paragraph()
    fmt = p.paragraph_format
    fmt.left_indent = fmt.right_indent = Cm(0.3)
    fmt.space_before = fmt.space_after = Pt(8)

    pr = p._p.get_or_add_pPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:fill"), "FFF4E5")
    pr.append(shading)
    borders = OxmlElement("w:pBdr")
    for edge in ("top", "left", "bottom", "right"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "6")
        el.set(qn("w:space"), "6")
        el.set(qn("w:color"), "E8A33D")
        borders.append(el)
    pr.append(borders)

    add_runs(p, text)
    for run in p.runs:
        run.font.color.rgb = RGBColor(0x8A, 0x54, 0x00)


def split_table_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def wrapped(lines: list[str], i: int, first: str) -> tuple[str, int]:
    """Склеивает мягкие переносы markdown: продолжение абзаца или пункта списка
    (обычная строка без своего маркера) относится к тому же абзацу."""
    parts = [first]
    i += 1
    while i < len(lines) and lines[i].strip() and not re.match(r"^[-*>|#`!]|^\s*\d+\.", lines[i].strip()):
        parts.append(lines[i].strip())
        i += 1
    return " ".join(parts), i


def render(doc, md_path: Path, base_level: int) -> None:
    lines = md_path.read_text(encoding="utf-8").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped == "---":
            i += 1
            continue
        if stripped.startswith("[←"):  # навигация внутри markdown — в Word не нужна
            i += 1
            continue

        if stripped.startswith("```"):
            block: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            add_code(doc, block)
            i += 1
            continue

        if m := IMAGE.match(stripped):
            add_image(doc, (DOCS / m.group(2)).resolve(), m.group(1))
            i += 1
            continue

        if m := HEADING.match(stripped):
            level = min(len(m.group(1)) + base_level, 9)
            doc.add_heading(LINK.sub(r"\1", m.group(2)), level=level)
            i += 1
            continue

        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = split_table_row(lines[i])
                if not all(set(c) <= set("-: ") and c for c in cells):  # строка-разделитель
                    rows.append(cells)
                i += 1
            width = max(len(r) for r in rows)
            add_table(doc, [r + [""] * (width - len(r)) for r in rows])
            continue

        if stripped.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip(">").strip())
                i += 1
            text = " ".join(quote)
            if text.startswith("📷"):
                add_placeholder(doc, text)
            else:
                add_runs(doc.add_paragraph(style="Intense Quote"), text)
            continue

        if m := BULLET.match(line):
            text, i = wrapped(lines, i, m.group(1))
            add_runs(doc.add_paragraph(style="List Bullet"), text)
            continue

        if m := NUMBERED.match(line):
            text, i = wrapped(lines, i, m.group(1))
            add_runs(doc.add_paragraph(style="List Number"), text)
            continue

        text, i = wrapped(lines, i, stripped)
        add_runs(doc.add_paragraph(), text)


def title_page(doc) -> None:
    for _ in range(4):
        doc.add_paragraph()
    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = t.add_run("Платформа поддержки сообщества")
    run.bold = True
    run.font.size = Pt(30)
    s = doc.add_paragraph()
    s.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = s.add_run("Руководство пользователя: все экраны, блоки и кнопки панели")
    run.font.size = Pt(13)
    run.font.color.rgb = RGBColor(0x55, 0x55, 0x66)
    doc.add_page_break()


def main() -> int:
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    for attr in ("left_margin", "right_margin"):
        setattr(section, attr, Cm(2.2))
    for attr in ("top_margin", "bottom_margin"):
        setattr(section, attr, Cm(2))

    title_page(doc)

    for n, name in enumerate(SOURCES):
        path = DOCS / name
        if not path.exists():
            print(f"  ! пропущен {name}")
            continue
        if n:
            doc.add_page_break()
        print(f"  + {name}")
        render(doc, path, base_level=0)

    doc.save(OUT)
    print(f"\nГотово: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
