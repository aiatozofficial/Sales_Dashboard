"""Keeps Sales_Dashboard_Data.xlsx equal to the database. The database always comes first: this module only reads it.

Every committed INSERT, UPDATE or DELETE on a table of this application is noticed at the database connection, so bulk
changes and management commands count too. A background thread then compares the changed tables with their worksheets,
by record ID, and writes only what differs. Nobody waits for it, and a failure can't affect the change itself: it is
logged and tried again. Whatever was missed while the application was off is caught up when it starts.
"""
import atexit
import datetime
import filecmp
import io
import json
import logging
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager

from django.apps import apps
from django.conf import settings
from django.core import mail
from django.core.files import locks
from django.db import connection, models
from django.db.backends.signals import connection_created
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

logger = logging.getLogger("excel_sync")

FILENAME = "Sales_Dashboard_Data.xlsx"
SHEETS = {
    "accounts_user": "Users",
    "accounts_employeeprofile": "Employee Profiles",
    "leads_lead": "Leads",
    "leads_leadassignment": "Lead Assignments",
    "leads_leadimportbatch": "Lead Import Batches",
    "leads_leadimportrow": "Lead Import Rows",
    "activities_leadactivity": "Lead Activities",
    "activities_followup": "Follow-ups",
    "audit_auditlog": "Audit Log",
}
ABOUT = "About"
STATUS, ACTIVE = "sync_status", "Active"
SECRET = re.compile(r"(^|_)(password|secret|token|api_key)$")
WRITE = re.compile(r'\s*(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+"?(\w+)"?', re.IGNORECASE)
NAVY = "0B2E42"
SETTLE_SECONDS = 1  # changes made together are written together
RETRY_SECONDS = (5, 15, 30, 60)
LOCK_SECONDS = 60
CELL_LIMIT = 32767  # characters, set by Excel
CHANGES = ("added", "updated", "deleted", "repaired")
KEEP_BACKUPS = 30


class SyncError(Exception):
    """The workbook could not be brought up to date. The database is not affected."""


def workbook_path():
    return settings.EXCEL_SYNC_DIR / FILENAME


def tracked_models():
    """{table: model} for the application's own tables. Django's tables hold sessions and permissions, not records."""
    return {m._meta.db_table: m for m in apps.get_models() if not m.__module__.startswith("django.") and m._meta.managed and not m._meta.proxy}


def exported_fields(model):
    return [f for f in model._meta.concrete_fields if isinstance(f, models.BooleanField) or not SECRET.search(f.column)]


# --- Values ----------------------------------------------------------------
def to_text(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return ILLEGAL_CHARACTERS_RE.sub("", str(value).replace("\r\n", "\n").replace("\r", "\n"))


def to_cell(value):
    """The Excel form of a database value. Excel knows no time zones, so times are in TIME_ZONE."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        value = timezone.make_naive(value) if timezone.is_aware(value) else value
        return value if value.year >= 1900 else value.isoformat(" ")
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day) if value.year >= 1900 else value.isoformat()
    if isinstance(value, (bool, float)):
        return value
    if isinstance(value, int):
        return value if abs(value) < 10**15 else str(value)  # Excel keeps 15 digits
    return to_text(value)[:CELL_LIMIT] or None


def same(old, new):
    if isinstance(old, datetime.datetime) and isinstance(new, datetime.datetime):
        return abs(old - new) < datetime.timedelta(milliseconds=2)  # Excel stores times as fractions of a day
    return isinstance(old, bool) == isinstance(new, bool) and old == new


def put(sheet, row, column, value, field=None):
    cell = sheet.cell(row, column)
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"  # never a formula, whatever the text starts with
    elif isinstance(value, datetime.datetime):
        cell.number_format = "yyyy-mm-dd hh:mm:ss" if isinstance(field, models.DateTimeField) else "yyyy-mm-dd"
    return cell


# --- Worksheets ------------------------------------------------------------
def sheet_name(table):
    return SHEETS.get(table, table)[:31]


def _header(sheet, column, name):
    cell = put(sheet, 1, column, name)
    cell.font = Font(bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor=NAVY)
    wide = name in ("remarks", "closing_remarks", "description", "metadata", "raw", "cleaned", "reason", "note")
    sheet.column_dimensions[get_column_letter(column)].width = 45 if wide else max(14, len(name) + 4)


def _open_sheet(book, table, names, warnings):
    """The worksheet of a table, {column name: number} and how much was added. Missing worksheets and columns are added."""
    title = sheet_name(table)
    if title in book.sheetnames:
        sheet = book[title]
        columns = {cell.value: cell.column for cell in sheet[1] if cell.value}
        if names[0] in columns:
            missing = [name for name in [*names, STATUS] if name not in columns]
            for number, name in enumerate(missing, start=max(columns.values()) + 1):
                _header(sheet, number, name)
                columns[name] = number
            return sheet, columns, len(missing)
        # Without the ID column no row can be recognised. Keep the sheet as it is and start a new one.
        warnings.append(f"Worksheet {title} has no {names[0]} column, so it is kept under another name and filled again.")
        sheet.title = f"{title[:20]} old {timezone.localtime():%H%M%S}"
    sheet = book.create_sheet(title)
    sheet.freeze_panes = "A2"
    columns = {name: number for number, name in enumerate([*names, STATUS], start=1)}
    for name, number in columns.items():
        _header(sheet, number, name)
    return sheet, columns, 1


def _sync_sheet(book, table, model):
    """Bring one worksheet up to date. Returns what was changed."""
    fields = exported_fields(model)
    names = [field.column for field in fields]
    key = [field.primary_key for field in fields].index(True)
    # One query, read completely before the slow part, so that the database is never held up.
    records = list(model._base_manager.order_by("pk").values_list(*[field.attname for field in fields]))
    warnings = []  # about what is written now
    sheet, columns, structure = _open_sheet(book, table, [names[key], *names[:key], *names[key + 1:]], warnings)
    result = {"records": len(records), "added": 0, "updated": 0, "deleted": 0, "repaired": structure, "warnings": warnings, "shortened": 0}

    def shortened(identifier, record, values):
        """{column number: message} for the texts of a record that don't fit into a cell."""
        found = {}
        for column, name, value, cell in zip(numbers, names, record, values):
            if isinstance(cell, str) and len(cell) == CELL_LIMIT and (length := len(to_text(value))) > CELL_LIMIT:
                found[column] = (f"{title}, ID {identifier}, {name}: {length:,} characters, but an Excel cell holds {CELL_LIMIT:,}. "
                                 "The workbook has the beginning; the database has the complete text.")
        return found

    numbers, title = [columns[name] for name in names], sheet_name(table)

    current, removed, repeated = {}, {}, []
    last = 1
    for number, row in enumerate(sheet.iter_rows(min_row=2, max_col=max(columns.values()), values_only=True), start=2):
        if any(value is not None for value in row):
            last = number
        identifier = row[numbers[key] - 1]
        if identifier is None:
            continue
        if str(row[columns[STATUS] - 1] or ACTIVE) != ACTIVE:
            removed[identifier] = (number, row)
        elif identifier in current:
            repeated.append(number)
        else:
            current[identifier] = (number, row)

    for record in records:
        values = [to_cell(value) for value in record]
        identifier = values[key]
        too_long = shortened(identifier, record, values)
        result["shortened"] += len(too_long)
        number, row = current.pop(identifier, (None, None))
        if number is None and identifier in removed:
            # Back in the database, for example from a backup. A different record that was given the same ID gets a new row.
            old_number, old = removed[identifier]
            if all(same(old[column - 1], value) for column, value in zip(numbers, values)):
                number, row = old_number, old
        if number is None:
            last += 1
            for column, value, field in zip(numbers, values, fields):
                if value is not None:
                    put(sheet, last, column, value, field)
            put(sheet, last, columns[STATUS], ACTIVE)
            result["added"] += 1
            warnings += too_long.values()
            continue
        changed = [(column, value, field) for column, value, field in zip(numbers, values, fields) if not same(row[column - 1], value)]
        for column, value, field in changed:
            put(sheet, number, column, value, field)
            if column in too_long:
                warnings.append(too_long[column])
        if row[columns[STATUS] - 1] != ACTIVE:
            put(sheet, number, columns[STATUS], ACTIVE)
            changed.append(STATUS)
        result["updated"] += bool(changed)

    # No longer in the database: the row stays as history and says so.
    for number, _ in current.values():
        put(sheet, number, columns[STATUS], f"Deleted from database, noticed {timezone.localtime():%Y-%m-%d %H:%M}")
        result["deleted"] += 1
    for number in reversed(repeated):  # second copies of a row that is still there
        sheet.delete_rows(number)
        last -= 1
        result["repaired"] += 1
    if any(result[name] for name in CHANGES):
        sheet.auto_filter.ref = f"A1:{get_column_letter(max(columns.values()))}{max(last, 1)}"
    return result


def _write_about(book, results):
    sheet = book[ABOUT] if ABOUT in book.sheetnames else book.create_sheet(ABOUT, 0)
    known = {row[0]: row for row in sheet.iter_rows(min_row=7, max_col=4, values_only=True) if row[0]}
    now = timezone.localtime().replace(tzinfo=None, microsecond=0)
    put(sheet, 1, 1, "Sales Dashboard data").font = Font(bold=True, size=14)
    put(sheet, 2, 1, "Last synchronised")
    put(sheet, 2, 2, now, models.DateTimeField())
    put(sheet, 3, 1, f"Times are in {settings.TIME_ZONE}. Passwords are never included.")
    put(sheet, 4, 1, "Written by the dashboard: change records there, because changes made here are replaced.")
    for column, name in enumerate(("Worksheet", "Database table", "Records in database", "Checked"), start=1):
        cell = put(sheet, 6, column, name)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=NAVY)
        sheet.column_dimensions[get_column_letter(column)].width = 28
    for number, table in enumerate(tracked_models(), start=7):
        title = sheet_name(table)
        row = (title, table, results[table]["records"], now) if table in results else known.get(title, (title, table, None, None))
        for column, value in enumerate(row, start=1):
            put(sheet, number, column, value, models.DateTimeField())


# --- The file --------------------------------------------------------------
def _check_folder(folder):
    """The second safeguard for the real files, after the temporary folders in the settings. Tests have a mail outbox."""
    if hasattr(mail, "outbox") and folder.resolve() in [live.resolve() for live in settings.EXCEL_LIVE_DIRS]:
        raise SyncError(f"Tests must not write to {folder}.")


@contextmanager
def _file_lock():
    """One writer at a time, also when several server processes run."""
    _check_folder(settings.EXCEL_SYNC_DIR)
    settings.EXCEL_SYNC_DIR.mkdir(parents=True, exist_ok=True)
    with open(settings.EXCEL_SYNC_DIR / ".sync.lock", "a+b") as handle:
        deadline = time.monotonic() + LOCK_SECONDS
        while not locks.lock(handle, locks.LOCK_EX | locks.LOCK_NB):
            if time.monotonic() > deadline:
                raise SyncError("Another synchronisation is still running.")
            time.sleep(0.1)
        try:
            yield
        finally:
            locks.unlock(handle)


def _stamp():
    return f"{timezone.localtime():%Y%m%d-%H%M%S}"


def _load():
    """The existing workbook, or None when a new one is needed."""
    path = workbook_path()
    if not path.exists():
        return None
    try:
        return load_workbook(path)
    except OSError as error:
        raise SyncError(f"{path.name} could not be opened: {error}") from error
    except Exception as error:  # openpyxl raises many kinds of errors for a damaged file
        kept = path.with_name(f"{path.stem}-damaged-{_stamp()}.xlsx")
        os.replace(path, kept)
        logger.error("%s was damaged (%s). It was kept as %s and a new one is written from the database.", path.name, error, kept.name)
        return None


def back_up():
    """Copy the workbook to the backups folder, unless the newest copy is the same, and delete the oldest copies.

    A workbook that is open in Excel can't be replaced, so the same one comes here again at every new try.
    """
    folder = settings.EXCEL_BACKUP_DIR
    _check_folder(folder)
    folder.mkdir(parents=True, exist_ok=True)
    newest = max(folder.glob("excel-*.xlsx"), default=None)
    if newest and filecmp.cmp(workbook_path(), newest, shallow=False):
        return newest
    while (target := folder / f"excel-{_stamp()}.xlsx").exists():  # never replace a backup
        time.sleep(0.2)
    shutil.copy2(workbook_path(), target)
    for old in sorted(folder.glob("excel-*.xlsx"))[:-KEEP_BACKUPS]:
        old.unlink()
    return target


def _save(book):
    """Write a new file and swap it in, so that a crash never leaves half a workbook."""
    path = workbook_path()
    partial = path.with_name(f"{path.stem}.partial")
    try:
        book.save(partial)
        os.replace(partial, path)
    except PermissionError as error:
        raise SyncError(f"{path.name} can't be replaced. It is probably open in Excel; close it there.") from error
    except OSError as error:
        raise SyncError(f"{path.name} could not be written: {error}") from error
    finally:
        partial.unlink(missing_ok=True)


def _compare(tables, book):
    """Make all changes to the workbook, in memory only. Returns it and what was changed. None: start a new one."""
    is_new = book is None
    if is_new:
        book = Workbook()
        book.remove(book.active)
    results = {table: _sync_sheet(book, table, model) for table, model in tracked_models().items() if is_new or tables is None or table in tables}
    changed = is_new or any(result[name] for result in results.values() for name in CHANGES)
    if changed:
        _write_about(book, results)
    return book, results, changed, is_new


def sync(tables=None, *, backup=False):
    """Bring the workbook up to date: the given tables, or all of them. Returns {table: what was changed}."""
    with _file_lock():
        book, results, changed, is_new = _compare(tables, _load())
        if changed:
            if backup and not is_new:
                back_up()
            _save(book)
    _log(results)
    return results


def _log(results):
    for table, result in results.items():
        if any(result[name] for name in CHANGES):
            logger.info("%s: %s added, %s updated, %s marked deleted", sheet_name(table), result["added"], result["updated"], result["deleted"])
        for warning in result["warnings"]:
            logger.warning("%s", warning)


def check():
    """What a synchronisation would change now. Strictly read-only: no lock, no log entry, and a damaged file stays in place."""
    path = workbook_path()
    try:
        data = path.read_bytes()
    except FileNotFoundError as error:
        raise SyncError(f"{path} does not exist yet.") from error
    except OSError as error:
        raise SyncError(f"{path.name} could not be opened: {error}") from error
    try:
        book = load_workbook(io.BytesIO(data))
    except Exception as error:
        raise SyncError(f"{path.name} is damaged ({error}). Nothing was changed. sync_excel keeps it under another name and writes a new one.") from error
    return _compare(None, book)[1]


def latest_workbook():
    """The up-to-date workbook for a download. It works even while the file on the server is open in Excel."""
    with _file_lock():
        book, results, changed, _ = _compare(None, _load())
        if not changed:
            return io.BytesIO(workbook_path().read_bytes())
        output = io.BytesIO()
        book.save(output)
        try:
            _save(book)
        except SyncError as error:
            logger.warning("%s The download is up to date; the file follows.", error)
            worker.mark(*tracked_models())
    _log(results)
    output.seek(0)
    return output


# --- Noticing changes ------------------------------------------------------
class Worker:
    def __init__(self):
        self.condition = threading.Condition()
        self.pending, self.backup, self.busy, self.thread = set(), False, False, None

    def mark(self, *tables, backup=False):
        """Ask for a synchronisation of these tables. Returns at once."""
        if not settings.EXCEL_SYNC:
            return
        with self.condition:
            self.pending.update(tables)
            self.backup |= backup
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.run, name="excel-sync", daemon=True)
                self.thread.start()
            self.condition.notify()

    def run(self):
        failures = 0
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending)
            time.sleep(SETTLE_SECONDS)
            if self.work():
                failures = 0
            else:
                time.sleep(RETRY_SECONDS[min(failures, len(RETRY_SECONDS) - 1)])
                failures += 1

    def work(self):
        with self.condition:
            tables, backup = self.pending, self.backup
            self.pending, self.backup, self.busy = set(), False, True
        try:
            sync(tables, backup=backup)
            return True
        except Exception as error:
            with self.condition:
                self.pending |= tables
                self.backup |= backup
            logger.error("The workbook is not up to date and will be tried again. The database is safe. %s", error, exc_info=not isinstance(error, SyncError))
            return False
        finally:
            self.busy = False
            connection.close()  # this thread's own connection

    def finish(self):
        """Write what is waiting before the process ends, for example after a management command."""
        if self.busy:
            self.pending.update(tracked_models())
        if self.pending:
            self.work()


worker = Worker()


def _watch(execute, sql, params, many, context):
    result = execute(sql, params, many, context)
    found = WRITE.match(sql) if isinstance(sql, str) else None
    if found and found[1] in tracked_models():
        # Runs after the commit, and never for a change that is rolled back.
        context["connection"].on_commit(lambda table=found[1]: worker.mark(table), robust=True)
    return result


def _on_connection(sender, connection, **kwargs):
    if connection.alias == "default" and _watch not in connection.execute_wrappers:
        connection.execute_wrappers.append(_watch)


def connect():
    """Called once when Django starts."""
    if settings.EXCEL_SYNC:
        connection_created.connect(_on_connection, dispatch_uid="excel_sync")
        atexit.register(worker.finish)


def start():
    """Called when the web server starts: create the workbook, or catch up with everything it missed."""
    worker.mark(*tracked_models(), backup=True)
