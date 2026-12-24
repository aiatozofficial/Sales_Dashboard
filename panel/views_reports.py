import logging

from django.conf import settings
from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import redirect
from django.urls import reverse

from accounts.permissions import admin_required, super_admin_required
from audit.services import record
from config.web import render_results
from reports import excel_sync
from reports.catalog import CATEGORIES, REPORTS, ReportForm
from reports.exporters import FORMATS, TooManyRows, display, export

PREVIEW_ROWS = 50


def _definition(key):
    if key not in REPORTS:
        raise Http404
    return REPORTS[key]


@admin_required
def reports(request):
    """The report centre opens with the most general report."""
    return report(request, "leads")


@admin_required
def report(request, key):
    definition = _definition(key)
    form = ReportForm(request.GET, definition=definition)
    groups = [(key, label, [r for r in REPORTS.values() if r.category == key]) for key, label in CATEGORIES.items()]
    context = {"definition": definition, "form": form, "formats": FORMATS, "groups": groups, "category": CATEGORIES[definition.category]}
    if form.is_valid():
        prepared = definition.prepare(form.get_filters())
        total = prepared.count()
        context.update(
            report=prepared, total=total, preview=[[display(v) for v in row] for row in prepared.preview(PREVIEW_ROWS)],
            truncated=total > PREVIEW_ROWS, preview_rows=PREVIEW_ROWS,
            pdf_limit=settings.PDF_MAX_ROWS if total > settings.PDF_MAX_ROWS else None,
        )
    return render_results(request, "panel/report.html", context)


@admin_required
def download(request, key):
    definition = _definition(key)
    form = ReportForm(request.GET, definition=definition)
    file_format = request.GET.get("format")
    back = f"{reverse('panel:report', args=[key])}?{request.GET.urlencode()}"
    if file_format not in FORMATS or not form.is_valid():
        messages.error(request, "Check the filters and choose a download format.")
        return redirect(back)
    prepared = definition.prepare(form.get_filters())
    try:
        response = export(prepared, file_format)
    except TooManyRows as error:
        messages.error(request, str(error))
        return redirect(back)
    record(request.user, "report.downloaded", None, f"Downloaded “{definition.title}” ({file_format})",
           metadata={"filters": prepared.filter_summary}, request=request)
    return response


@super_admin_required
def excel_workbook(request):
    """The whole database as one workbook. It contains the audit log, which only a Super Admin may read."""
    try:
        workbook = excel_sync.latest_workbook()
    except Exception:
        logging.getLogger("excel_sync").exception("The workbook could not be prepared for a download.")
        messages.error(request, "The Excel workbook could not be prepared. Your data is safe; try again in a minute.")
        return redirect("panel:reports")
    record(request.user, "report.downloaded", None, "Downloaded the Excel workbook with all data", request=request)
    return FileResponse(
        workbook, as_attachment=True, filename=excel_sync.FILENAME,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
