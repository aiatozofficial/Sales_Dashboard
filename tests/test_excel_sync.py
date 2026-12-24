import csv
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from accounts.models import User
from audit.models import AuditLog
from audit.services import record
from leads.importing import confirm_batch, create_batch, validate_batch
from leads.models import Lead, LeadImportRow
from leads.services import assign_leads
from reports import excel_sync

from .base import AppTestCase


class WorkbookTestCase(AppTestCase):
    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        override = override_settings(EXCEL_SYNC_DIR=folder / "excel", EXCEL_BACKUP_DIR=folder / "backups")
        override.enable()
        self.addCleanup(override.disable)
        self.folder = folder

    def rows(self, title, source=None):
        sheet = load_workbook(source or excel_sync.workbook_path())[title]
        header, *body = sheet.iter_rows(values_only=True)
        return [dict(zip(header, row)) for row in body]

    def edit(self, change):
        book = load_workbook(excel_sync.workbook_path())
        change(book)
        book.save(excel_sync.workbook_path())


class ExcelSyncTests(WorkbookTestCase):
    def test_first_run_exports_every_table_and_record_without_passwords(self):
        lead, *_ = self.make_leads(5, assigned_to=self.ann)
        self.log(lead, self.ann)
        excel_sync.sync()
        book = load_workbook(excel_sync.workbook_path())
        for table, model in excel_sync.tracked_models().items():
            sheet = book[excel_sync.sheet_name(table)]
            self.assertEqual(sheet.max_row - 1, model._base_manager.count(), table)
            self.assertNotIn("password", [cell.value for cell in sheet[1]])
        self.assertIn("must_change_password", self.rows("Users")[0])
        self.assertNotIn(self.ann.password.encode(), excel_sync.workbook_path().read_bytes())
        self.assertEqual(self.rows("Leads")[0]["phone"], lead.phone)
        excel_sync.check()
        self.assertFalse(any(r[n] for r in excel_sync.check().values() for n in ("added", "updated", "deleted", "repaired")))

    def test_new_and_changed_records_never_repeat(self):
        leads = self.make_leads(3)
        excel_sync.sync()
        Lead.objects.filter(pk=leads[1].pk).update(city="Pune")
        self.make_leads(2)
        for _ in range(3):
            excel_sync.sync({"leads_lead"})
        rows = self.rows("Leads")
        self.assertEqual([row["id"] for row in rows], list(Lead.objects.order_by("pk").values_list("pk", flat=True)))
        self.assertEqual(rows[1]["city"], "Pune")

    def test_text_is_kept_as_text(self):
        lead, = self.make_leads(1)
        Lead.objects.filter(pk=lead.pk).update(customer_name="=1+1", remarks="a\r\nb\x07 #N/A", city="#N/A", phone="+91 098")
        excel_sync.sync()
        cell = load_workbook(excel_sync.workbook_path())["Leads"]["B2"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))
        row, = self.rows("Leads")
        self.assertEqual((row["remarks"], row["city"], row["phone"]), ("a\nb #N/A", "#N/A", "+91 098"))
        self.assertEqual(excel_sync.sync()["leads_lead"]["updated"], 0)

    def test_deleted_records_stay_as_history(self):
        first, second = self.make_leads(2)
        excel_sync.sync()
        pk, name = second.pk, second.customer_name
        second.delete()
        excel_sync.sync()
        row = self.rows("Leads")[1]
        self.assertEqual((row["id"], row["customer_name"]), (pk, name))
        self.assertTrue(row["sync_status"].startswith("Deleted"))
        # A different record that is given the same ID doesn't overwrite it.
        new, = self.make_leads(1)
        Lead.objects.filter(pk=new.pk).update(id=pk)
        excel_sync.sync()
        self.assertEqual([row["id"] for row in self.rows("Leads")], [first.pk, pk, pk])
        self.assertEqual(self.rows("Leads")[1]["customer_name"], name)
        self.assertEqual(self.rows("Leads")[2]["customer_name"], new.customer_name)

    def test_repairs_missing_sheet_repeated_row_and_damaged_file(self):
        self.make_leads(3)
        excel_sync.sync()
        self.edit(lambda book: (book.remove(book["Users"]), book["Leads"].append([c.value for c in book["Leads"][2]])))
        excel_sync.sync()
        self.assertEqual((len(self.rows("Users")), len(self.rows("Leads"))), (4, 3))
        excel_sync.workbook_path().write_bytes(b"not a workbook")
        with self.assertLogs("excel_sync", "ERROR"):
            excel_sync.sync()
        self.assertEqual(len(self.rows("Leads")), 3)
        self.assertEqual(len(list((self.folder / "excel").glob("*-damaged-*"))), 1)

    def test_failure_leaves_database_and_file_alone_and_is_retried(self):
        self.make_leads(1)
        excel_sync.sync()
        before = excel_sync.workbook_path().read_bytes()
        self.make_leads(1)
        worker = excel_sync.Worker()
        worker.pending = {"leads_lead"}
        with mock.patch.object(connection, "close"):  # the test's own connection
            with mock.patch("reports.excel_sync.os.replace", side_effect=PermissionError), self.assertLogs("excel_sync", "ERROR"):
                self.assertFalse(worker.work())
            self.assertEqual((worker.pending, Lead.objects.count()), ({"leads_lead"}, 2))
            self.assertEqual(excel_sync.workbook_path().read_bytes(), before)
            self.assertTrue(worker.work())
        self.assertEqual((len(self.rows("Leads")), worker.pending), (2, set()))

    def test_backup_before_a_full_synchronisation(self):
        excel_sync.sync(backup=True)
        self.make_leads(1)
        excel_sync.sync(backup=True)
        excel_sync.sync(backup=True)  # nothing changed
        self.assertEqual(len(list((self.folder / "backups").glob("excel-*.xlsx"))), 1)

    def test_every_committed_write_is_noticed(self):
        leads = self.make_leads(2)
        with mock.patch.object(excel_sync.worker, "mark") as mark, connection.execute_wrapper(excel_sync._watch):
            with self.captureOnCommitCallbacks(execute=True):
                assign_leads([lead.pk for lead in leads], self.ann, actor=self.admin)
            self.assertEqual({call.args[0] for call in mark.call_args_list}, {"leads_lead", "leads_leadassignment", "audit_auditlog"})
            mark.reset_mock()
            with self.captureOnCommitCallbacks(execute=True):
                try:
                    with transaction.atomic():
                        record(self.admin, "x", None, "Rolled back")
                        raise ValueError
                except ValueError:
                    pass
                list(Lead.objects.all())
            mark.assert_not_called()

    def test_one_writer_at_a_time(self):
        with mock.patch.object(excel_sync, "LOCK_SECONDS", 0.2), excel_sync._file_lock():
            errors = []

            def other():
                try:
                    with excel_sync._file_lock():
                        pass
                except excel_sync.SyncError as error:
                    errors.append(error)

            thread = threading.Thread(target=other)
            thread.start()
            thread.join()
        self.assertEqual(len(errors), 1)

    def test_download_is_current_and_only_for_super_admins(self):
        url = reverse("panel:report_excel_workbook")
        for user, status in ((self.ann, 403), (self.admin, 403)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, status)
        self.assertNotContains(self.client.get(reverse("panel:reports")), "Download Excel")
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("panel:reports")), url)
        excel_sync.sync()
        lead, = self.make_leads(1)
        with mock.patch("reports.excel_sync.os.replace", side_effect=PermissionError), self.assertLogs("excel_sync", "WARNING"):
            response = self.client.get(url)  # the file on the server is open in Excel
            data = io.BytesIO(b"".join(response.streaming_content))
        self.assertEqual(self.rows("Leads", data)[0]["id"], lead.pk)
        self.assertTrue(AuditLog.objects.filter(action="report.downloaded").exists())
        self.assertEqual(User.objects.count(), 4)

    def snapshot(self):
        return {path.relative_to(self.folder): (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
                for path in self.folder.rglob("*") if path.is_file()}

    def test_check_is_strictly_read_only(self):
        with self.assertRaisesMessage(CommandError, "does not exist yet"):
            call_command("sync_excel", check=True)
        self.assertEqual(list(self.folder.iterdir()), [])  # not even an empty folder
        self.make_leads(2)
        excel_sync.sync()
        (self.folder / "excel" / ".sync.lock").unlink()
        self.make_leads(1)
        before = self.snapshot()
        with self.assertRaisesMessage(CommandError, "differs from the database"):
            call_command("sync_excel", check=True, stdout=io.StringIO())
        self.assertEqual(self.snapshot(), before)
        # A damaged file, and a worksheet without its ID column
        self.edit(lambda book: book["Leads"].delete_cols(1))
        before = self.snapshot()
        with self.assertNoLogs("excel_sync"):
            self.assertTrue(excel_sync.check()["leads_lead"]["warnings"])
        self.assertEqual(self.snapshot(), before)
        excel_sync.workbook_path().write_bytes(b"not a workbook")
        before = self.snapshot()
        with self.assertNoLogs("excel_sync"), self.assertRaisesMessage(CommandError, "is damaged"):
            call_command("sync_excel", check=True)
        self.assertEqual(self.snapshot(), before)

    def test_warns_when_a_text_does_not_fit_into_a_cell(self):
        exact, long = self.make_leads(2)
        Lead.objects.filter(pk=exact.pk).update(remarks="a" * excel_sync.CELL_LIMIT)
        with self.assertNoLogs("excel_sync", "WARNING"):
            excel_sync.sync()
        Lead.objects.filter(pk=long.pk).update(remarks="b" * 40000)
        with self.assertLogs("excel_sync", "WARNING") as logs:
            excel_sync.sync()
        self.assertEqual(len(logs.output), 1)
        self.assertIn(f"Leads, ID {long.pk}, remarks: 40,000 characters", logs.output[0])
        self.assertEqual(len(self.rows("Leads")[1]["remarks"]), excel_sync.CELL_LIMIT)
        self.assertEqual(len(Lead.objects.get(pk=long.pk).remarks), 40000)
        with self.assertNoLogs("excel_sync", "WARNING"):  # once, not at every synchronisation
            excel_sync.sync()
        output = io.StringIO()
        call_command("sync_excel", check=True, stdout=output)
        self.assertIn("1 text(s) longer than 32,767 characters", output.getvalue())

    def test_only_the_last_30_backups_are_kept(self):
        excel_sync.sync()
        folder = self.folder / "backups"
        folder.mkdir()
        others = ["before-clear-1.sqlite3", "sales-1.sqlite3", "before-test-cleanup-1.xlsx"]
        for name in others:
            (folder / name).write_bytes(b"x")
        stamps = [f"20270101-{number:06d}" for number in range(35)]
        with mock.patch.object(excel_sync, "_stamp", side_effect=stamps):
            for stamp in stamps:
                excel_sync.workbook_path().write_text(stamp)
                excel_sync.back_up()
        self.assertEqual(sorted(path.name for path in folder.glob("excel-*")), [f"excel-{stamp}.xlsx" for stamp in stamps[-30:]])
        self.assertTrue(all((folder / name).exists() for name in others))

    def test_retries_while_the_workbook_is_open_make_one_backup(self):
        excel_sync.sync()
        original = excel_sync.workbook_path().read_bytes()
        self.make_leads(1)
        worker = excel_sync.Worker()
        worker.pending, worker.backup = set(excel_sync.tracked_models()), True  # as after a start
        folder = self.folder / "backups"
        stamps = [f"20270101-{number:06d}" for number in range(9)]
        with mock.patch.object(connection, "close"), mock.patch.object(excel_sync, "_stamp", side_effect=stamps):
            with mock.patch("reports.excel_sync.os.replace", side_effect=PermissionError), self.assertLogs("excel_sync", "ERROR"):
                for _ in range(5):
                    self.assertFalse(worker.work())
            backup, = folder.glob("excel-*")
            self.assertEqual(backup.read_bytes(), original)
            self.assertTrue(worker.work())  # closed in Excel
            self.assertEqual((len(self.rows("Leads")), worker.pending), (1, set()))
            self.assertEqual([path.read_bytes() for path in folder.glob("excel-*")], [original])
            # The next change of the workbook is worth a backup again.
            self.make_leads(1)
            excel_sync.sync(backup=True)
        self.assertEqual(len(list(folder.glob("excel-*"))), 2)
        self.assertEqual(backup.read_bytes(), original)

    def test_a_backup_is_never_replaced(self):
        excel_sync.sync()
        with mock.patch.object(excel_sync, "_stamp", side_effect=["1", "1", "1", "2"]):
            first = excel_sync.back_up()
            before = first.read_bytes()
            self.make_leads(1)
            excel_sync.sync()
            second = excel_sync.back_up()
        self.assertEqual((first.name, second.name), ("excel-1.xlsx", "excel-2.xlsx"))
        self.assertEqual(first.read_bytes(), before)

    def test_id_used_again_before_a_synchronisation_saw_the_deletion(self):
        """A known limit: both records have one ID and nobody saw the first one go, so its row gets the new values."""
        lead, = self.make_leads(1)
        excel_sync.sync()
        pk = lead.pk
        lead.delete()
        new, = self.make_leads(1)
        Lead.objects.filter(pk=new.pk).update(id=pk)
        excel_sync.sync()
        row, = self.rows("Leads")
        self.assertEqual((row["id"], row["customer_name"], row["sync_status"]), (pk, new.customer_name, "Active"))


class LargeImportTests(WorkbookTestCase):  # a class of its own, so that it runs beside the others
    def test_largest_import(self):
        text = io.StringIO()
        writer = csv.writer(text)
        writer.writerow(["Customer Name", "Phone Number"])
        writer.writerows([f"Customer {number}", f"97{number:08d}"] for number in range(settings.IMPORT_MAX_ROWS))
        batch = create_batch(SimpleUploadedFile("large.csv", text.getvalue().encode()), user=self.admin)
        excel_sync.sync()
        validate_batch(batch.pk, {"customer_name": 0, "phone": 1})
        confirm_batch(batch.pk, user=self.admin)
        excel_sync.sync()
        book = load_workbook(excel_sync.workbook_path(), read_only=True)
        self.addCleanup(book.close)
        for title, model in (("Leads", Lead), ("Lead Import Rows", LeadImportRow)):
            ids = [row[0] for row in book[title].iter_rows(min_row=2, max_col=1, values_only=True)]
            self.assertEqual(len(ids), settings.IMPORT_MAX_ROWS)
            self.assertEqual(ids, list(model.objects.order_by("pk").values_list("pk", flat=True)))
        self.assertFalse(any(result[name] for result in excel_sync.check().values() for name in excel_sync.CHANGES))


class IsolationTests(AppTestCase):
    """Without any override: what a test does that knows nothing about the workbook."""

    def test_files_and_database_are_temporary(self):
        for folder in (settings.EXCEL_SYNC_DIR, settings.EXCEL_BACKUP_DIR):
            self.assertTrue(folder.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
            self.assertNotIn(folder, settings.EXCEL_LIVE_DIRS)
        self.assertFalse(settings.EXCEL_SYNC)
        self.assertIn("memory" if connection.vendor == "sqlite" else "test_", str(connection.settings_dict["NAME"]))
        self.client.force_login(self.owner)
        response = self.client.get(reverse("panel:report_excel_workbook"))
        self.assertEqual(response.status_code, 200)
        response.close()
        self.assertTrue(excel_sync.workbook_path().is_relative_to(settings.EXCEL_SYNC_DIR))

    def test_real_folders_are_refused(self):
        live, backups = settings.EXCEL_LIVE_DIRS
        with override_settings(EXCEL_SYNC_DIR=live), mock.patch("reports.excel_sync.open", create=True) as opened:
            for write in (excel_sync.sync, excel_sync.latest_workbook):
                with self.assertRaisesMessage(excel_sync.SyncError, "Tests must not write"):
                    write()
            opened.assert_not_called()
        with override_settings(EXCEL_BACKUP_DIR=backups), mock.patch("reports.excel_sync.shutil.copy2") as copied:
            with self.assertRaisesMessage(excel_sync.SyncError, "Tests must not write"):
                excel_sync.back_up()
            copied.assert_not_called()


class ProcessTestCase(SimpleTestCase):
    """Real processes with a real SQLite file and the background thread, all in a temporary folder."""

    START = """
import os, sys, time, threading
import django; django.setup()
from pathlib import Path
from django.conf import settings
from django.db import transaction
folder = Path(os.environ["SCRATCH"]).resolve()
assert all(Path(p).resolve().is_relative_to(folder) for p in (settings.DATABASES["default"]["NAME"], settings.EXCEL_SYNC_DIR, settings.EXCEL_BACKUP_DIR))
from accounts.models import User
from leads.models import Lead
from reports import excel_sync
def add(name):
    return Lead.objects.create(customer_name=name, phone=name, phone_key=name, created_by=User.objects.get())
def names():
    from openpyxl import load_workbook
    return sorted(row[1] for row in load_workbook(excel_sync.workbook_path())["Leads"].iter_rows(min_row=2, max_col=2, values_only=True))
def wait(name):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        try:
            if name in names(): return
        except OSError: pass
        time.sleep(0.2)
    sys.exit(f"{name} did not reach the workbook")
"""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.env = {**os.environ, "SCRATCH": str(self.folder), "DJANGO_SETTINGS_MODULE": "config.settings",
                    "DATABASE_URL": f"sqlite:///{(self.folder / 'db.sqlite3').as_posix()}", "EXCEL_SYNC": "on", "DEBUG": "on",
                    "EXCEL_SYNC_DIR": str(self.folder / "excel"), "EXCEL_BACKUP_DIR": str(self.folder / "backups")}
        self.finish(self.launch("""
from django.core.management import call_command
call_command("migrate", verbosity=0)
User.objects.create_superuser("a@x.test", "pw", full_name="A")
"""))

    def launch(self, code, *args):
        return subprocess.Popen([sys.executable, "-c", self.START + code, *args], env=self.env, cwd=settings.BASE_DIR,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def finish(self, process, status=0):
        output, errors = process.communicate(timeout=120)
        self.assertEqual(process.returncode, status, errors)
        return output


class ProcessTests(ProcessTestCase):
    def test_change_saved_just_before_a_crash_is_caught_up_by_the_next_start(self):
        self.finish(self.launch('add("lost"); os._exit(3)'), 3)
        self.assertEqual(self.finish(self.launch('print("lost" in names())')).strip(), "False")
        self.finish(self.launch('import config.wsgi; wait("lost")'))  # what the web server loads
        self.assertEqual(self.finish(self.launch('print(names())')).strip(), "['lost']")

    def test_uncommitted_changes_never_reach_the_workbook(self):
        self.finish(self.launch("""
def other():
    excel_sync.sync(); seen.append(names())
    from django.db import connection; connection.close()
seen = []
with transaction.atomic():
    add("open")
    thread = threading.Thread(target=other); thread.start(); thread.join()
assert seen == [[]], seen
wait("open")
"""))

    def test_several_processes_at_once_lose_and_repeat_nothing(self):
        processes = [self.launch('for i in range(10): add(f"{sys.argv[1]}-{i}"); time.sleep(0.05)', str(number)) for number in range(4)]
        for process in processes:
            self.finish(process)
        expected = sorted(f"{number}-{index}" for number in range(4) for index in range(10))
        self.assertEqual(self.finish(self.launch("print(names())")).strip(), str(expected))  # without another synchronisation
