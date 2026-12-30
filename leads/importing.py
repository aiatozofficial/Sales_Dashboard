"""Excel and CSV import: read -> map columns -> validate -> preview -> confirm.

The uploaded file itself is never stored. Its rows are kept in LeadImportRow, which is what
the preview, the error report and the import reports are built from.
"""
import csv
import datetime
import io
import re
import zipfile

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from openpyxl import load_workbook

from audit.services import record

from .models import Lead, LeadImportBatch, LeadImportRow
from .validation import clean_lead_row

Result = LeadImportRow.Result
CHUNK = 1000

# Lead field -> (label, required, header names recognised automatically)
IMPORT_FIELDS = {
    "customer_name": ("Customer name", True, ["customer name", "name", "customer", "full name", "lead name", "contact name", "contact person", "client name"]),
    "phone": ("Phone number", True, ["phone", "phone number", "mobile", "mobile number", "mobile no", "phone no", "contact", "contact number", "contact no", "whatsapp", "number"]),
    "email": ("Email", False, ["email", "email address", "e mail", "email id", "mail"]),
    "company_name": ("Company name", False, ["company", "company name", "organisation", "organization", "business", "business name", "firm"]),
    "source": ("Lead source", False, ["source", "lead source", "leadsource", "channel", "campaign"]),
    "city": ("City", False, ["city", "location", "town", "place"]),
    "product": ("Product or service", False, ["product", "service", "product or service", "product service", "requirement", "interested in"]),
    "priority": ("Priority", False, ["priority", "lead priority"]),
    "remarks": ("Remarks", False, ["remarks", "remark", "notes", "note", "comments", "comment", "description"]),
}


class ImportProblem(Exception):
    """A problem with the file that the administrator can fix. The message is shown to them."""


def _cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))  # Excel stores phone numbers as floats
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value).replace("\x00", "").strip()


def _read_xlsx(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > settings.IMPORT_MAX_BYTES * 20:
                raise ImportProblem("This workbook is too large once unpacked.")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.worksheets[0]
        sheet.reset_dimensions()
        yield from (([_cell_text(cell) for cell in row]) for row in sheet.iter_rows(values_only=True))
    except ImportProblem:
        raise
    except Exception as error:
        raise ImportProblem("This file could not be read as an Excel workbook. Save it again as .xlsx and retry.") from error


def _read_csv(data):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ImportProblem("This CSV uses an unknown text encoding. Save it as UTF-8 and retry.")
    if "\x00" in text:
        raise ImportProblem("This does not look like a CSV file.")
    first_line = text.lstrip().split("\n", 1)[0]
    delimiter = max(",;\t|", key=first_line.count)
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            yield [cell.strip() for cell in row]
    except csv.Error as error:
        raise ImportProblem(f"This CSV could not be read: {error}") from error


def read_rows(upload):
    """Returns (headers, [(row number, values)]). Row numbers match what the user sees in Excel."""
    name = upload.name.lower()
    if upload.size > settings.IMPORT_MAX_BYTES:
        raise ImportProblem(f"The file is larger than {settings.IMPORT_MAX_BYTES // 1024 // 1024} MB.")
    if name.endswith(".xlsx"):
        rows = _read_xlsx(upload.read())
    elif name.endswith(".csv"):
        rows = _read_csv(upload.read())
    else:
        raise ImportProblem("Choose an .xlsx or .csv file. Older .xls files need to be saved as .xlsx first.")

    headers, body = None, []
    for number, row in enumerate(rows, start=1):
        if not any(row):
            continue
        if headers is None:
            while row and not row[-1]:
                row.pop()
            headers = [header or f"Column {index}" for index, header in enumerate(row, start=1)]
            continue
        body.append((number, (row + [""] * len(headers))[: len(headers)]))
        if len(body) > settings.IMPORT_MAX_ROWS:
            raise ImportProblem(f"The file has more than {settings.IMPORT_MAX_ROWS:,} rows. Split it and import the parts.")
    if headers is None or not body:
        raise ImportProblem("The file needs a header row and at least one lead below it.")
    return headers, body


def guess_mapping(headers):
    """Returns {field: column index} for headers with a recognised name."""
    normalised = [re.sub(r"[^a-z0-9]+", " ", header.lower()).strip() for header in headers]
    mapping = {}
    for field, (_, _, aliases) in IMPORT_FIELDS.items():
        for alias in aliases:
            if alias in normalised and normalised.index(alias) not in mapping.values():
                mapping[field] = normalised.index(alias)
                break
    return mapping


@transaction.atomic
def create_batch(upload, *, user, default_source=""):
    headers, body = read_rows(upload)
    batch = LeadImportBatch.objects.create(
        original_filename=upload.name[-255:],
        uploaded_by=user,
        headers=headers,
        default_source=default_source,
        column_mapping=guess_mapping(headers),
        total_count=len(body),
    )
    LeadImportRow.objects.bulk_create(
        [LeadImportRow(batch=batch, row_number=number, raw=values) for number, values in body], batch_size=CHUNK
    )
    return batch


def _existing(field, values):
    values, found = list({value for value in values if value}), {}
    for start in range(0, len(values), CHUNK):
        found.update(Lead.all_objects.filter(**{f"{field}__in": values[start:start + CHUNK]}).values_list(field, "pk"))
    return found


def _mark_duplicates(rows):
    """Flag rows that match an existing lead, or an earlier row of the same file, by phone or email."""
    by_phone = _existing("phone_key", (row.cleaned["phone_key"] for row in rows))
    by_email = _existing("email", (row.cleaned["email"] for row in rows))
    seen_phone, seen_email = {}, {}
    for row in rows:
        phone, email = row.cleaned["phone_key"], row.cleaned["email"]
        lead_id = by_phone.get(phone) or (by_email.get(email) if email else None)
        if lead_id:
            field = "Phone number" if phone in by_phone else "Email"
            row.result, row.lead_id = Result.DUPLICATE, lead_id
            row.reason = f"{field} already belongs to lead LD-{lead_id:06d}"
        elif phone in seen_phone:
            row.result, row.reason = Result.DUPLICATE, f"Same phone number as row {seen_phone[phone]}"
        elif email and email in seen_email:
            row.result, row.reason = Result.DUPLICATE, f"Same email as row {seen_email[email]}"
        else:
            row.result, row.reason = Result.VALID, ""
            seen_phone[phone] = row.row_number
            if email:
                seen_email[email] = row.row_number


def _save_rows(rows):
    LeadImportRow.objects.bulk_update(rows, ["cleaned", "result", "reason", "lead"], batch_size=500)


def _update_counts(batch):
    counts = dict(batch.rows.order_by().values_list("result").annotate(Count("pk")))
    batch.duplicate_count = counts.get(Result.DUPLICATE, 0)
    batch.invalid_count = counts.get(Result.INVALID, 0)
    batch.imported_count = counts.get(Result.IMPORTED, 0)


def _lock(batch_id, *statuses):
    batch = LeadImportBatch.objects.select_for_update().get(pk=batch_id)
    if batch.status not in statuses:
        raise ImportProblem(f"This import is already {batch.get_status_display().lower()}.")
    return batch


@transaction.atomic
def validate_batch(batch_id, mapping):
    batch = _lock(batch_id, LeadImportBatch.Status.MAPPING, LeadImportBatch.Status.PREVIEW)
    rows = list(batch.rows.all())
    valid = []
    for row in rows:
        values = {field: row.raw[index] for field, index in mapping.items()}
        row.cleaned, problems = clean_lead_row(values)
        row.lead = None
        row.cleaned["source"] = row.cleaned["source"] or batch.default_source
        if problems:
            row.result, row.reason = Result.INVALID, "; ".join(problems)
        else:
            valid.append(row)
    _mark_duplicates(valid)
    _save_rows(rows)
    batch.column_mapping = mapping
    batch.status = LeadImportBatch.Status.PREVIEW
    _update_counts(batch)
    batch.save()
    return batch


@transaction.atomic
def confirm_batch(batch_id, *, user, request=None):
    """Store the valid rows as leads. Duplicates are checked again, since time may have passed."""
    batch = _lock(batch_id, LeadImportBatch.Status.PREVIEW)
    rows = list(batch.rows.filter(result=Result.VALID))
    _mark_duplicates(rows)
    ready = [row for row in rows if row.result == Result.VALID]
    leads = Lead.objects.bulk_create(
        [Lead(**row.cleaned, import_batch=batch, created_by=user) for row in ready], batch_size=500
    )
    for row, lead in zip(ready, leads, strict=True):
        row.lead, row.result = lead, Result.IMPORTED
    _save_rows(rows)
    batch.status = LeadImportBatch.Status.COMPLETED
    batch.completed_at = timezone.now()
    _update_counts(batch)
    batch.save()
    record(
        user, "leads.imported", batch, f"Imported {batch.imported_count} leads from {batch.original_filename}",
        metadata={"duplicates": batch.duplicate_count, "invalid": batch.invalid_count}, request=request,
    )
    return batch


@transaction.atomic
def cancel_batch(batch_id, *, user, request=None):
    batch = _lock(batch_id, LeadImportBatch.Status.MAPPING, LeadImportBatch.Status.PREVIEW)
    batch.status = LeadImportBatch.Status.CANCELLED
    batch.save(update_fields=["status"])
    record(user, "leads.import_cancelled", batch, f"Cancelled the import of {batch.original_filename}", request=request)
    return batch
