"""Production settings, SQLite with several people at once, backups, and the files Render uses."""
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from .test_excel_sync import ProcessTestCase

PRODUCTION = {"DEBUG": "off", "BEHIND_PROXY": "on", "SECRET_KEY": "only-for-tests-" * 5, "RENDER_EXTERNAL_URL": "https://sales-test.onrender.com", "PUBLIC_URL": "", "ALLOWED_HOSTS": "", "CSRF_TRUSTED_ORIGINS": ""}


class ProductionTests(ProcessTestCase):
    def test_simultaneous_changes_wait_for_each_other(self):
        """log_activity reads before it writes. Without the write lock at the start SQLite refuses about half of these."""
        self.finish(self.launch("""
from activities.models import LeadActivity
from activities.services import log_activity
from django.db import connection
from django.utils import timezone
user, leads, errors = User.objects.get(), [add(f"lead {n}") for n in range(8)], []
barrier = threading.Barrier(len(leads))
def work(lead):
    barrier.wait()
    for _ in range(6):
        try:
            log_activity(lead.pk, user=user, activity_type="CALL", outcome="NO_ANSWER", interaction_at=timezone.now(), remarks="x")
        except Exception as error:
            errors.append(repr(error))
    connection.close()
threads = [threading.Thread(target=work, args=(lead,)) for lead in leads]
for thread in threads: thread.start()
for thread in threads: thread.join()
assert not errors, (len(errors), errors[0])
assert LeadActivity.objects.count() == 48
"""))

    def test_exactly_one_thread_writes_the_workbook(self):
        self.finish(self.launch("""
import config.wsgi
def ask():
    for _ in range(50): excel_sync.worker.mark("leads_lead")
threads = [threading.Thread(target=ask) for _ in range(8)]
for thread in threads: thread.start()
for thread in threads: thread.join()
add("one"); wait("one")
assert [t.name for t in threading.enumerate()].count("excel-sync") == 1
"""))

    def test_web_server_catches_up_after_a_crash_in_production(self):
        self.env |= PRODUCTION
        self.finish(self.launch('add("lost"); os._exit(3)'), 3)
        self.finish(self.launch('import config.wsgi; wait("lost"); assert names() == ["lost"]'))

    def test_production_settings_https_and_static_files(self):
        self.env |= PRODUCTION
        self.finish(self.launch("""
from django.test import Client
host, https = "sales-test.onrender.com", {"HTTP_X_FORWARDED_PROTO": "https"}
assert settings.DEBUG is False and settings.ALLOWED_HOSTS == [host] and settings.CSRF_TRUSTED_ORIGINS == ["https://" + host]
assert settings.DATABASES["default"]["OPTIONS"]["transaction_mode"] == "IMMEDIATE"
settings.STATIC_ROOT = folder / "static"
from django.core.management import call_command
call_command("collectstatic", interactive=False, verbosity=0)
client = Client(HTTP_HOST=host, enforce_csrf_checks=True)
plain = client.get("/login/")
assert (plain.status_code, plain["Location"]) == (301, f"https://{host}/login/")
page = client.get("/login/", **https)
assert page.status_code == 200 and page["Strict-Transport-Security"]
assert client.get("/login/", HTTP_HOST="other.test", **{"HTTP_X_FORWARDED_PROTO": "https"}).status_code == 400
import re
html = page.content.decode()
css = re.search(r"/static/css/app\\.[0-9a-f]{12}\\.css", html)[0]
file = Client(HTTP_HOST=host).get(css, **https)
assert file.status_code == 200 and "immutable" in file["Cache-Control"]
form = {"username": "a@x.test", "password": "pw", "csrfmiddlewaretoken": re.search('csrfmiddlewaretoken" value="([^"]+)', html)[1]}
assert client.post("/login/", form, HTTP_ORIGIN="https://other.test", **https).status_code == 403
done = client.post("/login/", form, HTTP_ORIGIN="https://" + host, **https)
assert done.status_code == 302 and done.cookies["sessionid"]["secure"] and done.cookies["sessionid"]["httponly"]
"""))

    def test_backup_goes_to_the_backup_folder_and_is_complete(self):
        self.finish(self.launch("""
from django.core.management import call_command
add("kept"); call_command("backup_database")
"""))
        backup, = (self.folder / "backups").glob("sales-*")
        with closing(sqlite3.connect(backup)) as copy:
            self.assertEqual(copy.execute("SELECT customer_name FROM leads_lead").fetchall(), [("kept",)])
        self.assertEqual({path.name for path in self.folder.iterdir()}, {"db.sqlite3", "excel", "backups"})

    def test_backup_without_a_database_creates_nothing(self):
        self.env["DATABASE_URL"] = f"sqlite:///{(self.folder / 'missing.sqlite3').as_posix()}"
        before = sorted(path for path in self.folder.rglob("*") if path.is_file())
        process = self.launch('from django.core.management import call_command; call_command("backup_database")')
        self.assertIn("There is no database", process.communicate(timeout=60)[1])
        self.assertEqual(sorted(path for path in self.folder.rglob("*") if path.is_file()), before)


class RenderFilesTests(SimpleTestCase):
    def read(self, name):
        return (Path(settings.BASE_DIR) / name).read_bytes().decode()

    def test_one_worker_and_a_disk(self):
        script = self.read("render-start.sh")
        self.assertNotIn("\r", script)
        server = re.search(r"^exec gunicorn .*$", script, re.MULTILINE)[0]
        self.assertIn("--workers 1 ", server)
        self.assertNotIn("--preload", server)
        self.assertNotIn("--access-logfile", server)
        self.assertLess(script.index("ismount"), script.index("migrate"))

    def test_blueprint_holds_no_secret_and_uses_only_the_disk(self):
        blueprint = self.read("render.yaml")
        self.assertRegex(blueprint, r"key: SECRET_KEY\s+generateValue: true")
        for name in ("DATABASE_URL", "EXCEL_SYNC_DIR", "EXCEL_BACKUP_DIR"):
            self.assertRegex(blueprint, rf"key: {name}\s+value: (sqlite:///)?/var/data/")
        self.assertRegex(blueprint, r'key: DEBUG\s+value: "off"')
