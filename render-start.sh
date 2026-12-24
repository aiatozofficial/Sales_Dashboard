#!/usr/bin/env bash
# Starts the application on Render. The disk isn't available during the build, so everything about data happens here.
set -euo pipefail
DISK=/var/data

refuse() { echo "NOT STARTED: $1" >&2; exit 1; }

# Without the disk, data would go to temporary storage and be lost at the next deploy.
python -c "import os, sys; sys.exit(not os.path.ismount('$DISK'))" || refuse "no persistent disk is mounted at $DISK."
[ "${DATABASE_URL:-}" = "sqlite:///$DISK/db.sqlite3" ] || refuse "DATABASE_URL must be sqlite:///$DISK/db.sqlite3"
[ "${EXCEL_SYNC_DIR:-}" = "$DISK/excel" ] || refuse "EXCEL_SYNC_DIR must be $DISK/excel"
[ "${EXCEL_BACKUP_DIR:-}" = "$DISK/backups" ] || refuse "EXCEL_BACKUP_DIR must be $DISK/backups"

# A failed backup or migration stops the start: better no new version than one without a way back.
if [ -f "$DISK/db.sqlite3" ]; then python manage.py backup_database; fi
python manage.py migrate --noinput

# Render's cron jobs can't reach the disk.
(while sleep 86400; do python manage.py backup_database || echo "The daily backup failed." >&2; done) &

# One worker without --preload: exactly one thread writes the Excel workbook.
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-10000}" --workers 1 --threads 8 --timeout 120 --graceful-timeout 20
