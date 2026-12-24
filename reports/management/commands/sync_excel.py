"""Bring the Excel workbook up to date with the whole database, or check whether it is."""
from django.core.management.base import BaseCommand, CommandError

from reports import excel_sync


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="Only compare. Strictly read-only")

    def handle(self, *args, check, **options):
        try:
            results = excel_sync.check() if check else excel_sync.sync(backup=True)
        except excel_sync.SyncError as error:
            raise CommandError(str(error)) from error
        differences = 0
        for table, result in results.items():
            differences += sum(result[name] for name in excel_sync.CHANGES)
            self.stdout.write(
                f"{excel_sync.sheet_name(table):<22}{result['records']:>7} records   {result['added']} added, "
                f"{result['updated']} updated, {result['deleted']} marked deleted"
            )
            if result["shortened"]:
                self.stdout.write(self.style.WARNING(
                    f"  {result['shortened']} text(s) longer than {excel_sync.CELL_LIMIT:,} characters are shortened in Excel. The database has them complete."))
        if check and differences:
            raise CommandError("The workbook differs from the database. The figures show what a synchronisation would change.")
        self.stdout.write(self.style.SUCCESS("The workbook matches the database." if check else f"Up to date: {excel_sync.workbook_path()}"))
