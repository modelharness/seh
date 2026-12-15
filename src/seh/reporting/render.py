"""Deterministic report views and office-format rendering with explicit tools."""
from datetime import datetime, timezone
from importlib.metadata import version
from importlib.resources import files
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from ..inspection import InspectionError


def command(args, **kw):
    try:
        result = subprocess.run([str(x) for x in args], capture_output=True, text=True, timeout=180, **kw)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InspectionError("Renderer failed: " + str(error)) from error
    if result.returncode:
        raise InspectionError("Renderer failed: " + (result.stderr or result.stdout)[-4000:])
    return (result.stdout + result.stderr).strip()


def preflight(profile, formats):
    needed = ["jinja2"]
    if set(formats) & {"docx", "pdf"}:
        needed += ["docx"]
    if "pdf" in formats:
        needed += ["pypdf", "pdf2image"]
    for package in needed:
        if importlib.util.find_spec(package) is None:
            raise InspectionError("Missing reporting dependency " + package + "; install the pinned reporting extra")
    tools = {}
    required = (["dot"] if profile.get("figures", True) else []) + (["soffice", "pdftoppm"] if "pdf" in formats else [])
    for name in required:
        configured = profile.get("renderers", {}).get(name, name)
        path = shutil.which(configured)
        if path is None and Path(configured).is_file():
            path = str(Path(configured).resolve())
        if path is None:
            raise InspectionError("Missing renderer " + name + ": " + configured)
        tools[name] = str(Path(path).resolve())
    font = profile.get("renderers", {}).get("font_file")
    if set(formats) & {"docx", "pdf"}:
        if not font or not Path(font).is_file():
            raise InspectionError("Configure an existing Liberation Sans font_file for office rendering")
        tools["font_file"] = str(Path(font).resolve())
    versions = {
        name: command([path, "--version" if name == "soffice" else "-V" if name == "dot" else "-v"])
        for name, path in tools.items()
        if name != "font_file"
    }
    versions.update({p: version(p) for p in ("capellambse", "seh", "Jinja2")})
    if set(formats) & {"docx", "pdf"}:
        versions["python-docx"] = version("python-docx")
    if "pdf" in formats:
        versions["pypdf"] = version("pypdf")
    return tools, versions


def views(data, directory, tools, enabled=True):
    from .views import build_views
    return build_views(data, directory, tools, enabled, command)


def markdown(document, figures):
    from jinja2 import Environment, StrictUndefined
    env = Environment(undefined=StrictUndefined, keep_trailing_newline=True)
    env.filters["cell"] = lambda value: str(value).replace("|", "\\|").replace("\n", " ")
    env.filters["dash"] = lambda value: "---"
    source = files("seh.reporting").joinpath("templates", "report.md.j2").read_text(encoding="utf-8")
    return env.from_string(source).render(document=document, figures=figures)


def word(document, figures, output):
    from docx import Document
    from docx.enum.section import WD_ORIENT, WD_SECTION_START
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor
    from PIL import Image

    doc = Document()

    def setup(section, landscape):
        section.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
        section.page_width = Inches(11.69 if landscape else 8.27)
        section.page_height = Inches(8.27 if landscape else 11.69)
        section.left_margin = section.right_margin = Inches(0.7)
        section.top_margin = section.bottom_margin = Inches(0.65)
        section.header_distance = section.footer_distance = Inches(0.28)

    setup(doc.sections[0], False)
    for name in ("Normal", "Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3", "Header", "Footer"):
        style = doc.styles[name]
        style.font.name = "Liberation Sans"
        style.font.color.rgb = RGBColor(0, 0, 0)
    for style in doc.styles:
        for border in style.element.xpath("./w:pPr/w:pBdr"):
            border.getparent().remove(border)
    normal = doc.styles["Normal"]
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.08
    for name, size in [("Title", 24), ("Heading 1", 16), ("Heading 2", 12)]:
        doc.styles[name].font.size = Pt(size)
    footer = doc.sections[0].footer.paragraphs[0]
    footer.text = document["document_id"] + " | " + document["revision"] + " | Draft | Page "
    footer.style = doc.styles["Footer"]
    footer.runs[0].font.size = Pt(8)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    fixed = datetime(2000, 1, 1, tzinfo=timezone.utc)
    doc.core_properties.created = doc.core_properties.modified = fixed
    doc.core_properties.title = document["title"]
    doc.core_properties.author = "SEH"
    doc.add_paragraph(document["title"], "Title")
    doc.add_paragraph(document["document_id"] + " | Revision " + document["revision"], "Subtitle")
    for block in document["front"]:
        doc.add_paragraph(block["text"])
    doc.add_heading("Contents", 1)
    for section in document["sections"]:
        p = doc.add_paragraph()
        link = OxmlElement("w:hyperlink")
        link.set(qn("w:anchor"), section["id"])
        run = OxmlElement("w:r")
        text = OxmlElement("w:t")
        text.text = section["title"]
        run.append(text)
        link.append(run)
        p._p.append(link)
        p.paragraph_format.space_after = Pt(2)
        for block in section["blocks"]:
            if block["kind"] == "subheading" and block.get("id"):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.25)
                p.paragraph_format.space_after = Pt(2)
                link = OxmlElement("w:hyperlink")
                link.set(qn("w:anchor"), block["id"])
                run = OxmlElement("w:r")
                text = OxmlElement("w:t")
                text.text = block["text"]
                run.append(text)
                link.append(run)
                p._p.append(link)
    doc.add_page_break()
    landscape = False

    def add_figure(key, caption):
        item = figures[key]
        if item.get("status") == "disabled_by_profile":
            doc.add_paragraph("Figure rendering disabled by the report profile. Model relationships remain available in tables and JSON.")
            return
        keys = [key] + item.get("continuations", [])
        for fkey in keys:
            image = output.parent / figures[fkey]["png"]
            with Image.open(image) as im:
                ratio = im.height / im.width
                natural_width = (
                    im.width / 160
                    if figures[fkey].get("kind") in ("architecture_blank", "functional_exchange_flow")
                    else float("inf")
                )
            available = doc.sections[-1].page_width.inches - 1.4
            max_height = 5.4 if landscape else 5.5
            width = min(available, max_height / ratio, natural_width)
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            p.add_run().add_picture(str(image), width=Inches(width))
            cap = doc.add_paragraph(caption + (" continued" if fkey != key else ""))
            cap.paragraph_format.space_after = Pt(9)
            for run in cap.runs:
                run.italic = True
                run.font.size = Pt(9)

    for bookmark_id, section in enumerate(document["sections"], 1):
        if section["landscape"] != landscape:
            doc.add_section(WD_SECTION_START.NEW_PAGE)
            landscape = section["landscape"]
            setup(doc.sections[-1], landscape)
        heading = doc.add_heading(section["title"], 1)
        start = OxmlElement("w:bookmarkStart")
        start.set(qn("w:id"), str(bookmark_id))
        start.set(qn("w:name"), section["id"])
        end = OxmlElement("w:bookmarkEnd")
        end.set(qn("w:id"), str(bookmark_id))
        heading._p.insert(0, start)
        heading._p.append(end)
        for block in section["blocks"]:
            if block["kind"] == "paragraph":
                doc.add_paragraph(block["text"])
            elif block["kind"] == "subheading":
                heading = doc.add_heading(block["text"], 2)
                if block.get("id"):
                    bookmark_id += 1000
                    start = OxmlElement("w:bookmarkStart")
                    start.set(qn("w:id"), str(bookmark_id))
                    start.set(qn("w:name"), block["id"])
                    end = OxmlElement("w:bookmarkEnd")
                    end.set(qn("w:id"), str(bookmark_id))
                    heading._p.insert(0, start)
                    heading._p.append(end)
            elif block["kind"] == "requirement_heading":
                doc.add_heading(block["text"], 3)
            elif block["kind"] == "figure":
                add_figure(block["figure_id"], block["caption"])
            elif block["kind"] == "table":
                t = doc.add_table(rows=1, cols=len(block["headers"]))
                t.autofit = False
                available = doc.sections[-1].page_width.inches - 1.4
                weights = block.get("widths") or ([1.25, 2.8, 2.8] if len(block["headers"]) == 3 else [1] * len(block["headers"]))
                if len(weights) != len(block["headers"]):
                    weights = [1] * len(block["headers"])
                widths = [Inches(available * weight / sum(weights)) for weight in weights]
                for c, width in zip(t.columns, widths):
                    c.width = width
                trpr = t.rows[0]._tr.get_or_add_trPr()
                repeat = OxmlElement("w:tblHeader")
                trpr.append(repeat)
                for cell, text in zip(t.rows[0].cells, block["headers"]):
                    cell.text = text
                for row in block["rows"]:
                    for cell, text in zip(t.add_row().cells, row):
                        cell.text = text
                borders = OxmlElement("w:tblBorders")
                for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
                    el = OxmlElement("w:" + edge)
                    el.set(qn("w:val"), "single")
                    el.set(qn("w:sz"), "4")
                    el.set(qn("w:color"), "D9D9D9")
                    borders.append(el)
                t._tbl.tblPr.append(borders)
                for ri, row in enumerate(t.rows):
                    # Keep rows intact; unlimited height lets wrapped text expand.
                    cant = OxmlElement("w:cantSplit")
                    row._tr.get_or_add_trPr().append(cant)
                    for cell in row.cells:
                        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                        tcpr = cell._tc.get_or_add_tcPr()
                        margins = OxmlElement("w:tcMar")
                        for side in ("top", "left", "bottom", "right"):
                            el = OxmlElement("w:" + side)
                            el.set(qn("w:w"), "75")
                            el.set(qn("w:type"), "dxa")
                            margins.append(el)
                        tcpr.append(margins)
                        shade = OxmlElement("w:shd")
                        shade.set(qn("w:fill"), "DDE7EF" if ri == 0 else "F5F7F9" if ri % 2 == 0 else "FFFFFF")
                        tcpr.append(shade)
                        for p in cell.paragraphs:
                            p.paragraph_format.space_after = Pt(3)
                            p.paragraph_format.line_spacing = 1.0
                            for run in p.runs:
                                run.font.size = Pt(9 if landscape else 10)
                                run.bold = ri == 0
                doc.add_paragraph().paragraph_format.space_after = Pt(1)
                for row in t.rows:
                    for cell, width in zip(row.cells, widths):
                        cell.width = width
    doc.save(output)


def pdf_and_pages(docx, tools, directory):
    from pypdf import PdfReader
    env = os.environ.copy()
    env["SAL_FONTPATH"] = str(Path(tools["font_file"]).parent)
    with tempfile.TemporaryDirectory(prefix="seh-lo-") as tmp:
        uri = Path(tmp).resolve().as_uri()
        log = command(
            [
                tools["soffice"],
                "-env:UserInstallation=" + uri,
                "--headless",
                "--convert-to",
                "pdf:writer_pdf_Export",
                "--outdir",
                str(directory),
                str(docx),
            ],
            env=env,
        )
    pdf = directory / (docx.stem + ".pdf")
    if not pdf.is_file() or pdf.stat().st_size == 0:
        raise InspectionError("LibreOffice did not produce " + pdf.name + "\n" + log)
    reader = PdfReader(pdf)
    if not reader.pages:
        raise InspectionError("Empty PDF")
    qa = directory / "qa" / docx.stem
    qa.mkdir(parents=True)
    command([tools["pdftoppm"], "-r", "110", "-png", str(pdf), str(qa / "page")])
    images = sorted(qa.glob("page-*.png"))
    if len(images) != len(reader.pages):
        raise InspectionError("PDF page images do not match page count")
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    if not text.strip():
        raise InspectionError("PDF has no extractable content")
    (qa / "conversion.log").write_text(log, encoding="utf-8")
    return dict(pages=len(reader.pages), page_images=len(images), visual_review="not_run", pdf_text=text)
