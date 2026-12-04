# PostgreSQL testing and production-readiness checklist

For the person who sets up the server, and for the owner who signs off each stage.

Nothing here has been carried out yet. The application has been tested on SQLite only. **It must not go live until
stage 2 has passed on PostgreSQL.**

## Rules

- Do not run migrations against a database that holds real data without an approved backup that has been restored once.
- Use a separate server or database for testing. Never point a test at the live database.
- Use made-up customers until the owner approves real data in writing.
- Passwords and `SECRET_KEY` go in `.env` on the server. Never put them in Git, email or chat.

## Stage 1: separate test environment

- [ ] Install a PostgreSQL version that the installed Django version supports (see the Django release notes).
- [ ] Create a user and an empty database that are only for testing:

  ```sql
  CREATE ROLE sales_test LOGIN CREATEDB PASSWORD 'choose-one';
  CREATE DATABASE sales_test OWNER sales_test ENCODING 'UTF8' TEMPLATE template0;
  ```

  `CREATEDB` is needed only here: the test suite creates and deletes its own database, named `test_sales_test`.
- [ ] Use a separate copy of the project with its own `.env`:

  ```
  DEBUG=on
  SECRET_KEY=<a new one>
  DATABASE_URL=postgres://sales_test:choose-one@localhost:5432/sales_test
  ```

  Special characters in the password must be URL-encoded (`@` becomes `%40`).
- [ ] Confirm which database is in use before going further. It must print `postgresql` and `sales_test`:

  ```powershell
  .\.venv\Scripts\python manage.py shell -c "from django.db import connection as c; print(c.vendor, c.settings_dict['NAME'])"
  ```

## Stage 2: PostgreSQL tests

Automated:

- [ ] `python manage.py test tests`: every test passes.
- [ ] `python manage.py migrate` on the empty test database finishes without errors.
- [ ] `python manage.py makemigrations --check --dry-run` reports no changes.
- [ ] `python manage.py seed_demo` creates sample data.

By hand, on the sample data. These are the areas where PostgreSQL behaves differently from SQLite:

| Check | Expected result |
|---|---|
| Two administrators confirm a distribution of the same unassigned leads at the same moment | Each lead gets one owner. Nothing is assigned twice and no error page appears |
| Two people save an interaction on the same lead at the same moment | Both appear in the timeline, and the lead shows the later status |
| Log an interaction between midnight and 5:30 am India time, then open Performance > Trends and the activity report | It is counted on the correct local day |
| Sort leads and employees by name, with capitals, small letters and accents mixed | The order is sensible. It may differ slightly from SQLite |
| Search with capitals, small letters, part of a phone number, `%` and `_` | The same leads are found as on SQLite |
| Import a file with invalid rows, duplicates and long text | Clear messages for each row, and no half-finished import |
| Import 20,000 rows, then distribute them | Finishes. Note the time (on SQLite: 21 s to check, 19 s to import, 4 s to distribute) |
| Download every report as Excel, CSV and PDF | Files open, and totals match the screen |
| Sign in as an employee and open another employee's lead by its address | "Page not found" |

- [ ] All checks above passed. Anything that failed was fixed and stage 2 was repeated.

## Stage 3: backup and restore drill

- [ ] `pg_dump` and `pg_restore` are installed on the server, the same major version as the database or newer.
- [ ] `python manage.py backup_database --dir D:\backups` creates a `.dump` file. If `pg_dump` is not found, add
      `--pg-dump "C:\Program Files\PostgreSQL\<version>\bin\pg_dump.exe"`.
- [ ] Restore it into a **new, empty** database, never over an existing one:

  ```powershell
  createdb -U postgres -O sales_test sales_restore
  pg_restore -U postgres --dbname=sales_restore --no-owner --role=sales_test --exit-on-error D:\backups\sales-<date>.dump
  ```

- [ ] Point the test copy at `sales_restore`. Sign-in works, and the number of leads, activities and audit entries matches.
- [ ] Write down how long the restore took and who can do it.

## Stage 4: production server

**Settings in `.env`**

| Setting | Value |
|---|---|
| `DEBUG` | `off` |
| `SECRET_KEY` | New, at least 50 random characters, not used anywhere else |
| `DATABASE_URL` | The production database. Its user does not need `CREATEDB` |
| `ALLOWED_HOSTS` | The site address, for example `sales.example.com` |
| `CSRF_TRUSTED_ORIGINS` | The same with `https://`, for example `https://sales.example.com` |
| `BEHIND_PROXY` | `on`, if the proxy below is configured as described |
| `TIME_ZONE`, `DEFAULT_COUNTRY_CODE`, `NATIONAL_NUMBER_LENGTH` | Check that they match the business |
| `PDF_FONT_PATH` | A font covering the scripts used in customer names, if any are not Latin |

Do not set `HTTPS_ONLY=off` in production.

**Database**

- [ ] The database is new and empty, and accepts connections only from the application server.
- [ ] The owner approved running `migrate` on it. Then: `python manage.py migrate`.

**Application**

- [ ] `python manage.py collectstatic --noinput`
- [ ] `python manage.py check --deploy` shows at most W005 and W021. Both are optional HSTS choices (see HTTPS below).
- [ ] Start it with `python -m waitress --listen=127.0.0.1:8000 config.wsgi:application`. Use this form: Windows may block
      `waitress-serve.exe`.
- [ ] It runs as a service or scheduled task, under an account without administrator rights, and returns after a restart.
- [ ] Only **one** process runs. The sign-in lockout counter is held in its memory and starts again at zero after a restart.

**HTTPS and proxy** (Caddy, nginx or IIS)

- [ ] The certificate is valid and renews automatically. `http://` redirects to `https://`.
- [ ] The proxy overwrites `X-Forwarded-Proto`, appends to `X-Forwarded-For`, and passes on the original `Host`.
- [ ] The proxy accepts uploads of at least 11 MB and waits at least 120 seconds for an answer. Large imports need both.
- [ ] Port 8000 and the database port cannot be reached from outside.
- [ ] Browsers remember for 30 days that the site is HTTPS-only. Extend this to subdomains only if all of them use HTTPS.

**Backups and monitoring**

- [ ] The backup from stage 3 runs daily. One copy goes to another machine or location, encrypted.
- [ ] Somebody is told when a backup fails. The restore drill is repeated every three months.
- [ ] Application output is saved to a file that is rotated. By default it goes only to the console.
- [ ] Somebody is told when `/login/` stops answering or the disk is nearly full.

## Stage 5: accounts and data

- [ ] No demo data: the production database was never filled with `seed_demo`, and no address ends in `@demo.example`.
- [ ] The first Super Admin was created with `python manage.py createsuperuser`, with a unique password.
- [ ] Administrators and employees were created in the application and have changed their temporary passwords.
- [ ] The owner decided who may see and download customer data, and how long it is kept.
- [ ] The owner approved the first import of real customers. Start with a small file and check it before the rest.

## Stage 6: checks before opening it to the team

- [ ] Sign in on a computer, an iPhone and an Android phone, in the browsers the team uses. So far it was tested only in
      Microsoft Edge, including at phone and tablet sizes.
- [ ] One complete run with made-up customers: import, distribute, log a call, set and complete a follow-up, download a report.
- [ ] An employee cannot open `/manage/` or another employee's lead.
- [ ] Five wrong passwords lock the account for 15 minutes.
- [ ] Remove the made-up customers by starting again with a fresh database.

## Going back to the previous version

1. Stop the application and take a backup.
2. Return to the previous Git tag, then run `pip install -r requirements.txt` and `collectstatic`.
3. If the newer version changed the database, restore the backup taken before the update into a new database and point
   `DATABASE_URL` at it. Anything entered since that backup is lost, so decide quickly.
4. Start the application and repeat the stage 6 checks.

Before every later update: take a backup, try the update on the test environment, then update production.

## Sign-off

| Stage | Done by | Date | Approved by |
|---|---|---|---|
| 1 Test environment | | | |
| 2 PostgreSQL tests | | | |
| 3 Backup and restore | | | |
| 4 Production server | | | |
| 5 Accounts and data | | | |
| 6 Final checks | | | |
