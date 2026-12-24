"""Write a timestamped database backup and delete old ones."""
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--dir", default=str(settings.EXCEL_BACKUP_DIR))
        parser.add_argument("--keep", type=int, default=30, help="How many backups to keep (0 keeps all)")
        parser.add_argument("--pg-dump", default="pg_dump", help="Path to pg_dump if it isn't on PATH")

    def handle(self, *args, **options):
        folder = Path(options["dir"])
        folder.mkdir(parents=True, exist_ok=True)
        db = settings.DATABASES["default"]
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        if db["ENGINE"].endswith("sqlite3"):
            target, pattern = folder / f"sales-{stamp}.sqlite3", "sales-*.sqlite3"
            if not Path(db["NAME"]).is_file():  # connecting would create an empty database
                raise CommandError(f"There is no database at {db['NAME']}.")
            partial = target.with_suffix(".partial")
            partial.unlink(missing_ok=True)
            with closing(sqlite3.connect(db["NAME"], timeout=60)) as source, closing(sqlite3.connect(partial)) as copy:
                source.backup(copy)
                if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise CommandError(f"The copy is damaged, so it was not kept as a backup: {partial}")
            partial.replace(target)
        else:
            target, pattern = folder / f"sales-{stamp}.dump", "sales-*.dump"
            program = shutil.which(options["pg_dump"])
            if not program:
                raise CommandError("pg_dump was not found. Pass its location with --pg-dump.")
            partial = target.with_suffix(".partial")
            command = [program, "--format=custom", f"--file={partial}", f"--dbname={db['NAME']}"]
            for flag, key in (("--host", "HOST"), ("--port", "PORT"), ("--username", "USER")):
                if db.get(key):
                    command.append(f"{flag}={db[key]}")
            # The password goes through the environment so it never shows in the process list.
            result = subprocess.run(command, env={**os.environ, "PGPASSWORD": db.get("PASSWORD", "")}, capture_output=True, text=True)
            if result.returncode:
                partial.unlink(missing_ok=True)
                raise CommandError(f"pg_dump failed: {result.stderr.strip()}")
            partial.rename(target)
        if options["keep"]:
            for old in sorted(folder.glob(pattern))[: -options["keep"]]:
                old.unlink()
        self.stdout.write(self.style.SUCCESS(f"Backup written to {target}"))
