# Sales Management & Employee Performance Tracking

Django application for importing leads, distributing them among sales employees, logging every
customer interaction, and reporting on the results.

## Run it locally (Windows, PowerShell)

```powershell
py -3.13 -m venv .venv                     # skip if .venv exists
.\.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env                     # skip if .env exists; then set SECRET_KEY
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py runserver
```

Open http://127.0.0.1:8000.

**Sample data** (development only): `python manage.py seed_demo`. It prints the accounts and password.

**Start for real**: use an empty database (delete `db.sqlite3`, or point `DATABASE_URL` at a new PostgreSQL
database), run `migrate`, then `python manage.py createsuperuser`. That account is the Super Admin. Create
everyone else from the application; each new account gets a one-time link with which its owner chooses a password.

## PostgreSQL

Create a database and user, then set this in `.env` and run `migrate`:

```
DATABASE_URL=postgres://sales:password@localhost:5432/sales
```

Without `DATABASE_URL`, development uses a SQLite file. Production refuses to start without it.
Run `python manage.py test tests` against PostgreSQL before going live (the database user needs `CREATEDB`).

## Production

Follow the [production checklist](docs/production-checklist.md). It includes PostgreSQL testing, which **has not been
done yet**. In short:

1. In `.env`: `DEBUG=off`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `DATABASE_URL`, a fresh `SECRET_KEY`.
2. `python manage.py migrate` and `python manage.py collectstatic --noinput`
3. `.\.venv\Scripts\python -m waitress --listen=127.0.0.1:8000 config.wsgi:application`
4. Put a reverse proxy with an HTTPS certificate (Caddy, nginx, IIS) in front. Set `BEHIND_PROXY=on` only if
   that proxy overwrites `X-Forwarded-Proto` and appends to `X-Forwarded-For`.
5. Schedule `python manage.py backup_database --dir D:\backups` daily (Windows Task Scheduler). It uses `pg_dump`,
   keeps the latest 30 files, and can be restored with `pg_restore`. Keep a copy on another machine.

Run one waitress process: the sign-in lockout counter is kept in that process's memory. To run several, configure a
shared Django cache first.

## Where things are

| Folder | Contents |
|---|---|
| `accounts` | User model, roles, sign-in, employee profiles |
| `leads` | Leads, importing (`importing.py`), assignment and distribution (`services.py`) |
| `activities` | Interactions and follow-ups (`services.py`) |
| `reports` | Performance figures (`metrics.py`), report list (`catalog.py`), Excel/CSV/PDF (`exporters.py`) |
| `audit` | Append-only audit log |
| `panel` / `workspace` | Admin pages / employee pages |
| `tests` | `python manage.py test tests` |

The menu and breadcrumbs are defined in `accounts/templatetags/navigation.py`. Colours, text sizes and spacing are the
variables at the top of `static/css/app.css`; use those instead of new values.

Rules worth keeping when extending it:

- Lead lookups for users start from `Lead.objects.visible_to(user)`.
- Ownership changes only in `leads/services.py`; status changes only in `activities.services.log_activity`.
- Performance figures come only from `reports/metrics.py`.

## How figures are defined

- **Successful connection**: a phone call in which the customer was reached, including "asked to call back".
- **Calls** count for the person who logged them. **Qualified** and **converted** count for the lead's owner at that
  moment, even if an administrator records the change. A conversion stops counting if the lead later leaves Converted.
- **Conversion rate** on performance pages: of the leads assigned in the period, the share converted so far. Under
  "Leads received": of the leads received in the period.
- **Overview pages**: "Right now" figures ignore the date filter; "In the period" figures follow it.
- **Follow-up pages**: Overdue, Today and Upcoming never overlap and add up to All pending. A follow-up missed earlier
  today is under Overdue. The "Today's follow-ups" report lists everything pending that is due today, late or not.
- **Active leads / workload**: all statuses except Converted, Not Interested, Invalid and Lost.
- **Duplicate**: same phone number (ignoring formatting and the home country code) or same email as an existing lead
  or an earlier row in the file. Set the country with `DEFAULT_COUNTRY_CODE` and `NATIONAL_NUMBER_LENGTH`.

## Limits

Imports: 10 MB and 20,000 rows per file. PDF: 2,000 rows (Excel and CSV have no limit). PDF reports need
`PDF_FONT_PATH` for names in non-Latin scripts.
