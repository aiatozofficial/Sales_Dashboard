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
everyone else from the application, with a temporary password (replaced at the first sign-in) or a one-time link with which
its owner chooses a password.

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

Sign-in failures are counted from the audit log, so the protection also works after a restart and with several processes.

## Excel copy of the data

`excel/Sales_Dashboard_Data.xlsx` holds every record of the database, one worksheet per table, and follows each change
within a few seconds (`reports/excel_sync.py`). The database stays the only source: changes made in the workbook are replaced.

- A Super Admin downloads the current workbook under Reports & downloads, **Export / Download Excel**. It contains the audit log.
- `python manage.py sync_excel` synchronises now; `python manage.py sync_excel --check` only compares and writes nothing.
- Changes are noticed at the database connection, so new code needs nothing extra. Changes made outside the application,
  for example in a database tool, are caught up at the next start, download or `sync_excel`.
- Records deleted from the database stay in the workbook, marked in the column `sync_status`. Passwords are never written.
- Failures are written to `excel/excel_sync.log` and tried again. Close the file in Excel if it can't be replaced.
- Excel cells hold 32,767 characters. Longer texts are shortened there, with a warning in the log; the database keeps them.
- Tests write to temporary folders, and `excel_sync.py` refuses the real ones while tests run.
- A new column or table appears by itself. Give a new table a worksheet name in `SHEETS`.
- `.env`: `EXCEL_SYNC=off` turns it off, `EXCEL_SYNC_DIR` moves the folder. The last 30 copies are in `backups` (`EXCEL_BACKUP_DIR`).

## Render

`render.yaml` describes the service: one paid instance with a disk at `/var/data`, which holds the SQLite database, the
workbook, its log and the backups. Everything else on Render is wiped at each deploy, so `render-start.sh` refuses to
start when the disk is missing or a path points elsewhere.

1. Render, New, Blueprint: choose the repository and the branch `main`. `SECRET_KEY` is generated there.
2. The first start creates an empty database. In the Shell of the service: `python manage.py createsuperuser`.
3. Try it with made-up data, restart the service, and check that the data is still there. Then stop using other copies:
   they don't share data.
4. Sign in with a wrong password once and read the address in the audit log. It must be your own public address. If it is
   an address of Render, failed sign-ins of all people count together (`audit/services.py`).

- Keep `--workers 1` and never add `--preload`: the thread that writes the workbook has to run once, inside the worker.
- No access log is written, because it would contain password setup links.
- Import large files outside working hours. While an import is saved, other people's changes wait.

**Backups.** Every start and every 24 hours write a checked copy to `/var/data/backups` (the latest 30 are kept). They are
on the same disk as the database, so **copy them to another place at least once a week, and before every deploy**. Add your
SSH key to Render first, then, on your own computer, with the name and region shown under Connect, SSH:

```powershell
ssh YOUR_SERVICE@ssh.YOUR_REGION.render.com "cd /opt/render/project/src && python manage.py backup_database"
scp -s -r YOUR_SERVICE@ssh.YOUR_REGION.render.com:/var/data/backups D:\sales-backups
```

Keep the copies encrypted and never in Git: they contain customer data. Try one regularly: point `DATABASE_URL` of a local
copy of the project at it and sign in. Render advises against its own disk snapshots for recovering a database.

**Restore.** Suspend other work, open the Shell, and keep the present file before replacing it:

```bash
cd /var/data && cp db.sqlite3 db-before-restore.sqlite3 && cp backups/sales-<date>.sqlite3 db-new.sqlite3 && mv db-new.sqlite3 db.sqlite3
```

Then restart the service at once. The workbook follows by itself.

## Where things are

| Folder | Contents |
|---|---|
| `accounts` | User model, roles, sign-in (`backends.py`, `throttle.py`), employee IDs, temporary passwords and setup links (`services.py`) |
| `leads` | Leads, importing (`importing.py`), assignment and distribution (`services.py`) |
| `activities` | Interactions and follow-ups (`services.py`), live team updates (`feed.py`) |
| `reports` | Performance figures (`metrics.py`), Advanced Analytics (`analytics.py`), the rules behind "What the records show" (`insights.py`), employee productivity (`productivity.py`), chart data (`charts.py`), report list (`catalog.py`), Excel/CSV/PDF (`exporters.py`) |
| `audit` | Append-only audit log |
| `panel` / `workspace` | Admin pages / employee pages |
| `tests` | `python manage.py test tests` |

The menu and breadcrumbs are defined in `accounts/templatetags/navigation.py`. Colours, text sizes and spacing are the
variables at the top of `static/css/app.css`; use those instead of new values. The logo is `static/img/logo.png`.

Charts: `reports/charts.py` describes each chart once, with its figures and the chart types it offers, and
`static/js/charts.js` draws it. A chart type is only another view of the same figures. To offer a new one, add it to
`VIEWS` in `charts.py` and to the drawing code.

Rules worth keeping when extending it:

- Lead lookups for users start from `Lead.objects.visible_to(user)`.
- Ownership changes only in `leads/services.py`; status changes only in `activities.services`
  (`log_activity`, and `close_lead` for a lead that needs no more work).
- Performance figures come only from `reports/metrics.py`.
- `objects` of leads, assignments, interactions and follow-ups leaves out leads deleted from the dashboard;
  `Lead.all_objects` has every lead. A `Count("leads")` of another model must filter `leads__removed_at` itself.

## Deleting imported leads

A Super Admin can delete imported leads from the dashboard: ticked ones in Lead management, or a whole import under Lead
import. They disappear from every page, figure and report for everybody. Nothing is erased: the lead gets the marks
`removed_at` and `removed_by`, and its other fields, history and follow-ups stay as they were, also in the Excel copy.
**Lead import > Deleted leads** lists them and restores them. Both actions are in the audit log. A deleted lead still
counts as a duplicate, so importing the same customer again does not create a second record.

## Advanced Analytics

`/manage/analytics/` (administrators only) has seven sections: Overview, Trends, Pipeline, Sources, Follow-ups, Employees
and Lost leads. The former `/manage/performance/` address leads there with its filters. Every section ends with
"How these figures are counted", and the figures open the leads or follow-ups behind them.

- "What the records show" follows fixed rules, no guessing. A comparison needs at least 20 records on each side (10 pending
  follow-ups for one employee), a difference of 10 points and one that is unlikely to be chance. The limits are at the top
  of `reports/insights.py`.
- Before the first record nothing is known: charts leave those days empty, and a period is compared with the one before only
  if that one is complete.
- The filters `attention`, `became`, `since`, `until` and `credited` of the lead list serve these links.

## Follow-up alarms

At the time of a follow-up, its employee gets an alarm sound (about 15 seconds, or until they react) and a card with the lead's name on whichever page of the dashboard
is open (`static/js/alarms.js`, fed by `workspace.views.alarms`). The card stays until it is opened or dismissed, or the
follow-up is done. It needs an open dashboard; after that, one missed within the last hour still rings, and older ones are
under Overdue. In another tab or program they get a notification of the computer, once they allowed it with **Turn on** (offered
on their pages and under Settings). Browsers offer that on `https://` and `localhost` only, and it needs the dashboard open in
some tab. **Test alert** under Settings plays one at once. Browsers play sound only once the person has clicked or typed on the site.

## Report of one employee

**Employees > Report** downloads everything about one person: summary, results over time, the leads they hold that were received in the period, interactions and
follow-ups. The employee's own page offers it for a chosen period, as Excel or PDF. **Employees > Download** gives one Excel
file per employee in a ZIP file. `reports.catalog.employee_report` lists the parts.

## How figures are defined

- **Successful connection**: a phone call in which the customer was reached, including "asked to call back".
- **Calls** count for the person who logged them. **Qualified** and **converted** count for the lead's owner at that
  moment, even if an administrator records the change. A conversion stops counting if the lead later leaves Converted.
- **Connected leads**: different leads reached by phone; successful connections counts the calls. **Leads contacted**
  counts leads with any logged interaction, answered or not.
- **Close lead** ends a lead as Invalid, Not Interested or Lost without an interaction. It counts under Lost or Invalid, but
  not as a call, interaction, contacted lead or first response. A pending follow-up is cancelled.
- **Edit remarks** corrects an interaction in place and changes no figure. The person who logged it and administrators can
  do it while they have access to the lead. It is marked as edited, and the audit log keeps the old wording.
- **First response**: from the assignment to the first interaction the present owner recorded, in clock hours. It uses
  the time of recording, so dating an interaction back changes nothing. After a reassignment the new owner's time starts
  again. The median covers only answered leads, so it is always shown with "x of y leads".
- **No first contact**: open leads on which the present owner has recorded nothing since receiving them. **Stagnant**:
  open leads without anything recorded by the present owner for more than `STAGNANT_LEAD_DAYS` (7) calendar days,
  counted from the assignment at the earliest. Unassigned leads belong to neither.
- **Lost**: moved to Lost or Not Interested in the period and still there. Invalid is counted apart. Reasons are not
  recorded.
- **Conversion rate** on performance pages: of the leads assigned in the period, the share converted so far. Under
  "Leads received": of the leads received in the period.
- **Source conversion rate**: of the leads of a source received in the period, the share converted so far, whoever owns them.
  It is not the employee conversion rate, which starts from assignments. Leads without a source are listed as "Not recorded".
- **Share of closed leads won**: converted, divided by converted plus lost, by the day of the result.
- **Age of open leads**: calendar days since the lead was received. **Time in each status**: median clock hours by the time of
  recording, only for leads that left the status in the period, and only with at least 5 of them.
- **Overview pages**: the cards show the situation right now. Each chart names its own period.
- **Follow-up completion**: of the follow-ups due in the period up to now, the share completed. "On time" means on the
  due day or earlier. "Follow-ups completed" counts by the day of completion, so the two numbers can differ.
- **Lead stages**: In progress is Call Attempted, Connected, Interested and Follow-up Required. Closed without sale is
  Not Interested, Invalid and Lost.
- **A share of nothing** (no calls, no leads assigned) is shown as a dash and left empty in downloads, never as 0%.
- **Follow-up pages**: Overdue, Today and Upcoming never overlap and add up to All pending. A follow-up missed earlier
  today is under Overdue. The "Today's follow-ups" report lists everything pending that is due today, late or not.
- **Active leads / workload**: all statuses except Converted, Not Interested, Invalid and Lost.
- **Duplicate**: same phone number (ignoring formatting and the home country code) or same email as an existing lead
  or an earlier row in the file. Set the country with `DEFAULT_COUNTRY_CODE` and `NATIONAL_NUMBER_LENGTH`.

## Accounts

- People sign in with their email address, username or employee ID. An employee ID and a username are made automatically
  unless you enter your own; both are unique in the database.
- **Passwords**: the employee list and each account page show whether a password is set, with **Set up password** or
  **Reset password** beside it. Both give a link that works once, within 3 days (`PASSWORD_RESET_TIMEOUT`), or a temporary
  password that is replaced at the first sign-in. There is no mail server: copy the link and send it yourself. A new link
  ends the earlier ones; a reset also ends the old password and all sessions at once, and lifts the pause described below.
- Links contain the address with which the application was opened. A link made at `127.0.0.1` opens only on that computer.
- Links and passwords are not stored. The logs hide the secret part of a link (`config/logs.py`); a proxy in front of the
  application keeps its own access log, so exclude `/welcome/` there.
- An Admin manages employees. Only a Super Admin manages administrators and reads the audit log.
- Five failed sign-ins for one account from one address, or 40 from one address, pause sign-in there for 15 minutes.

## Limits

Imports: 10 MB and 20,000 rows per file. PDF: 2,000 rows (Excel and CSV have no limit). PDF reports need
`PDF_FONT_PATH` for names in non-Latin scripts.
