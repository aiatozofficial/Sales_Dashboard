import logging
import tempfile
import zipfile

from django.conf import settings
from django.contrib import messages
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.template.defaultfilters import pluralize
from django.urls import reverse

from accounts.models import User
from accounts.permissions import admin_required, super_admin_required
from audit.services import record
from config.web import render_results
from reports import catalog, excel_sync
from reports.catalog import CATEGORIES, REPORTS, ReportForm
from reports.exporters import FORMATS, TooManyRows, display, export, file_name, to_pdf, to_xlsx, xlsx_file
from reports.periods import PeriodForm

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


def _employee_file_name(user):
    return file_name(f"{user.profile.employee_id} {user.full_name} report")


@admin_required
def employee_report(request, pk):
    """Everything about one employee in one file: results, leads, interactions and follow-ups."""
    user = get_object_or_404(User.objects.employees().select_related("profile"), pk=pk)
    form, file_format = PeriodForm(request.GET), request.GET.get("format", "xlsx")
    if file_format not in ("xlsx", "pdf") or not form.is_valid():
        messages.error(request, "Check the dates and choose a download format.")
        return redirect("panel:employee_detail", pk=pk)
    period, name = form.get_period(), _employee_file_name(user)
    parts = catalog.employee_report(user, period)
    try:
        response = to_xlsx(*parts, filename=name) if file_format == "xlsx" else to_pdf(*parts, filename=name, name=f"Report of {user.full_name}")
    except TooManyRows as error:
        messages.error(request, str(error))
        return redirect(f"{reverse('panel:employee_detail', args=[pk])}?{request.GET.urlencode()}")
    record(request.user, "report.downloaded", user, f"Downloaded the report of {user} ({file_format})",
           metadata={"filters": f"Period: {period}"}, request=request)
    return response


@admin_required
def employee_reports(request):
    """The same for every employee, as separate Excel files in one ZIP file."""
    people, form = list(User.objects.employees().select_related("profile")), PeriodForm(request.GET, default="all")
    if not people or not form.is_valid():
        messages.error(request, "Check the dates." if people else "There are no employees yet.")
        return redirect("panel:employees")
    period, used = form.get_period(), set()
    output = tempfile.SpooledTemporaryFile(max_size=5 * 1024 * 1024)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:  # .xlsx files are compressed already
        for user in people:
            name = _employee_file_name(user)
            name = f"{name}-{user.pk}" if name in used else name
            used.add(name)
            with xlsx_file(catalog.employee_report(user, period)) as book:
                archive.writestr(f"{name}.xlsx", book.read())
    output.seek(0)
    record(request.user, "report.downloaded", None, f"Downloaded the reports of {len(people)} employee{pluralize(len(people))} as separate files",
           metadata={"filters": f"Period: {period}"}, request=request)
    return FileResponse(output, as_attachment=True, filename=f"{file_name('employee reports')}.zip", content_type="application/zip")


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
