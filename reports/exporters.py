"""Writes a report as CSV, Excel or PDF."""
import csv
import datetime
import io
import re
import tempfile
from xml.sax.saxutils import escape

from django.conf import settings
from django.http import FileResponse, StreamingHttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

NAVY = "0B2E42"
LOGO = settings.BASE_DIR / "static" / "img" / "logo.png"
FORMATS = {"xlsx": "Excel (.xlsx)", "csv": "CSV (.csv)", "pdf": "PDF (.pdf)"}


class TooManyRows(Exception):
    pass


def display(value):
    """Text form of a value, for the preview, CSV and PDF."""
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).strftime("%d %b %Y %H:%M")
    if isinstance(value, datetime.date):
        return value.strftime("%d %b %Y")
    return str(value)


def neutralise(text):
    """Stop spreadsheet programs from running customer-supplied text as a formula."""
    if text and text[0] in "=+-@\t\r" and not re.fullmatch(r"[+-]?[\d\s().\-]+", text):
        return "'" + text
    return text


class _Echo:
    def write(self, value):
        return value


def to_csv(report, *, filename):
    writer = csv.writer(_Echo())

    def lines():
        yield "﻿"  # lets Excel recognise UTF-8
        yield writer.writerow(report.columns)
        for row in report.rows():
            yield writer.writerow([neutralise(display(value)) for value in row])

    response = StreamingHttpResponse(lines(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
    return response


def _add_sheet(workbook, report):
    sheet = workbook.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", report.title)[:31])
    sheet.freeze_panes = "A2"
    for index, name in enumerate(report.columns, start=1):
        wide = name in ("Remarks", "Reason", "Details")
        sheet.column_dimensions[get_column_letter(index)].width = 45 if wide else max(14, len(name) + 3)

    def header(name):
        cell = WriteOnlyCell(sheet, value=name)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(vertical="center")
        return cell

    def body(value):
        if isinstance(value, datetime.datetime):
            cell = WriteOnlyCell(sheet, value=timezone.localtime(value).replace(tzinfo=None, microsecond=0))
            cell.number_format = "dd mmm yyyy hh:mm"
            return cell
        if isinstance(value, datetime.date):
            cell = WriteOnlyCell(sheet, value=value)
            cell.number_format = "dd mmm yyyy"
            return cell
        if value is None or isinstance(value, (int, float)):
            return value
        cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("", str(value))[:32767])
        cell.data_type = "s"  # never a formula, whatever the text starts with
        return cell

    sheet.append([header(name) for name in report.columns])
    for row in report.rows():
        sheet.append([body(value) for value in row])


def xlsx_file(reports):
    """One workbook with a worksheet for each report."""
    workbook = Workbook(write_only=True)
    for report in reports:
        _add_sheet(workbook, report)
    # Large workbooks spill to disk instead of staying in memory.
    output = tempfile.SpooledTemporaryFile(max_size=5 * 1024 * 1024)
    workbook.save(output)
    output.seek(0)
    return output


def to_xlsx(*reports, filename):
    return FileResponse(
        xlsx_file(reports), as_attachment=True, filename=f"{filename}.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _pdf_fonts():
    if not settings.PDF_FONT_PATH:
        return "Helvetica", "Helvetica-Bold"
    if "ReportFont" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("ReportFont", settings.PDF_FONT_PATH))
    return "ReportFont", "ReportFont"


def to_pdf(*reports, filename, name=""):
    """One document. Each report starts on a new page. name: the title of the whole, if there are several."""
    total = sum(report.count() for report in reports)
    if total > settings.PDF_MAX_ROWS:
        raise TooManyRows(
            f"This report has {total:,} rows. PDF is limited to {settings.PDF_MAX_ROWS:,}; "
            "choose Excel or CSV, or narrow the filters."
        )
    regular, bold = _pdf_fonts()
    page, name = landscape(A4), name or reports[0].title

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(colors.HexColor("#526A78"))
        canvas.drawString(12 * mm, 8 * mm, name)
        canvas.drawRightString(page[0] - 12 * mm, 8 * mm, f"Page {document.page}")
        canvas.restoreState()

    story = []
    for report in reports:
        story += [*([PageBreak()] if story else []), *_pdf_section(report, page, regular, bold)]
    output = io.BytesIO()
    SimpleDocTemplate(
        output, pagesize=page, title=name, leftMargin=12 * mm, rightMargin=12 * mm,
        topMargin=12 * mm, bottomMargin=15 * mm,
    ).build(story, onFirstPage=footer, onLaterPages=footer)
    output.seek(0)
    return FileResponse(output, as_attachment=True, filename=f"{filename}.pdf", content_type="application/pdf")


def _pdf_section(report, page, regular, bold):
    size = 8 if len(report.columns) <= 9 else 6.5 if len(report.columns) <= 13 else 5.5
    cell = ParagraphStyle("cell", fontName=regular, fontSize=size, leading=size * 1.25, splitLongWords=True)
    head = ParagraphStyle("head", parent=cell, fontName=bold, textColor=colors.white)
    title = ParagraphStyle("title", fontName=bold, fontSize=16, leading=20, textColor=colors.HexColor(f"#{NAVY}"))
    note = ParagraphStyle("note", fontName=regular, fontSize=9, leading=12, textColor=colors.HexColor("#526A78"))

    texts = [[display(value)[:600] for value in row] for row in report.rows()]
    available = page[0] - 24 * mm
    # Width follows the longest word (so headings don't break) and the typical content length.
    weights = []
    for index, name in enumerate(report.columns):
        lengths = [len(row[index]) for row in texts[:200]] or [0]
        longest_word = max((len(word) for word in name.split()), default=4)
        weights.append(min(max(longest_word * 1.25, sum(lengths) / len(lengths), max(lengths) * 0.6), 34) + 2)
    widths = [available * weight / sum(weights) for weight in weights]

    data = [[Paragraph(escape(name), head) for name in report.columns]]
    data += [[Paragraph(escape(text).replace("\n", "<br/>"), cell) for text in row] for row in texts]
    table = LongTable(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(f"#{NAVY}")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F7F9")]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#DDE7EC")),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]))

    rows = len(texts)
    heading = [
        Paragraph(escape(report.title), title),
        Paragraph(escape(report.filter_summary), note),
        Paragraph(f"{rows:,} row{'' if rows == 1 else 's'}. Generated {display(timezone.now())}", note),
    ]
    logo = Image(LOGO, height=17 * mm, width=17 * mm * 572 / 371, mask="auto")
    return [
        Table([[heading, logo]], colWidths=[available - 32 * mm, 32 * mm], style=[
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (1, 0), (1, 0), "RIGHT"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]),
        Spacer(1, 5 * mm),
        table if texts else Paragraph("No records match these filters.", note),
    ]


WRITERS = {"csv": to_csv, "xlsx": to_xlsx, "pdf": to_pdf}


def file_name(title):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return f"{slug}-{timezone.localdate():%Y-%m-%d}"


def export(report, file_format):
    return WRITERS[file_format](report, filename=file_name(report.title))
