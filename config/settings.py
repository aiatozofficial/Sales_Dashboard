"""Project settings. Everything secret or machine-specific comes from the environment (.env)."""
import atexit
import ipaddress
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name):
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


DEBUG = env_bool("DEBUG", False)

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Set SECRET_KEY in .env (see .env.example).")

def local_network_addresses():
    """This computer's own addresses on the office network, so others can open the development server too."""
    try:
        addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []
    return [address for address in addresses if ipaddress.ip_address(address).is_private and not address.startswith("127.")]


# The address the team uses, such as http://10.10.30.34:8000. Setup links and "Sign in at" use it, whatever
# address the administrator happens to be using. Empty: the address of the administrator's own request.
# Render provides its own address, which counts unless PUBLIC_URL is set.
PUBLIC_URL = (os.environ.get("PUBLIC_URL", "").strip() or os.environ.get("RENDER_EXTERNAL_URL", "").strip()).rstrip("/")
if PUBLIC_URL and urlsplit(PUBLIC_URL).scheme not in ("http", "https"):
    raise ImproperlyConfigured("PUBLIC_URL must start with http:// or https://, for example http://10.10.30.34:8000")

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS") or (["localhost", "127.0.0.1", *local_network_addresses()] if DEBUG else [])
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
if PUBLIC_URL:
    ALLOWED_HOSTS.append(urlsplit(PUBLIC_URL).hostname)
    CSRF_TRUSTED_ORIGINS.append(f"{urlsplit(PUBLIC_URL).scheme}://{urlsplit(PUBLIC_URL).netloc}")
CSRF_FAILURE_VIEW = "accounts.views.csrf_failure"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "accounts",
    "audit",
    "leads",
    "activities",
    "reports",
    "panel",
    "workspace",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "accounts.middleware.HtmxRedirectMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Every view needs a login unless it is explicitly marked otherwise.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "accounts.middleware.PrivatePagesMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "accounts.middleware.ForcePasswordChangeMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "activities.context_processors.follow_up_counts",
            ],
        },
    },
]

# SQLite suits one server process with a disk of its own, as on Render. Use PostgreSQL for more than that.
DATABASE_URL = os.environ.get("DATABASE_URL", "")
if not DATABASE_URL and not DEBUG:
    raise ImproperlyConfigured("Set DATABASE_URL when DEBUG is off, for example sqlite:////var/data/db.sqlite3 or a postgres:// address.")
DATABASES = {
    "default": dj_database_url.parse(
        DATABASE_URL or f"sqlite:///{(BASE_DIR / 'db.sqlite3').as_posix()}",
        conn_max_age=60,
        conn_health_checks=True,
    )
}
if DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    # Take the write lock when a transaction starts. SQLite otherwise refuses a transaction that has read before it writes
    # with "database is locked" as soon as somebody else is writing, without waiting. timeout: seconds to wait for a turn.
    DATABASES["default"]["OPTIONS"] = {"transaction_mode": "IMMEDIATE", "timeout": 60}

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["accounts.backends.AccountNameBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
     "OPTIONS": {"user_attributes": ("email", "username", "full_name")}},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24 * 3  # how long a password setup link works
LOGIN_MAX_FAILURES = 5  # for one account, from one address
LOGIN_MAX_FAILURES_PER_ADDRESS = 40  # for any accounts; an office usually shares one address
LOGIN_LOCKOUT_SECONDS = 15 * 60

LANGUAGE_CODE = "en"
TIME_ZONE = os.environ.get("TIME_ZONE", "Asia/Kolkata")
USE_I18N = False
USE_TZ = True
DATE_FORMAT = "d M Y"
DATETIME_FORMAT = "d M Y, g:i A"

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# --- Security -------------------------------------------------------------
HTTPS_ONLY = env_bool("HTTPS_ONLY", not DEBUG)
SECURE_SSL_REDIRECT = HTTPS_ONLY
SESSION_COOKIE_SECURE = HTTPS_ONLY
CSRF_COOKIE_SECURE = HTTPS_ONLY
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30 if HTTPS_ONLY else 0
BEHIND_PROXY = env_bool("BEHIND_PROXY", False)
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SESSION_COOKIE_AGE = 60 * 60 * 12
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

# --- Application limits ---------------------------------------------------
IMPORT_MAX_BYTES = 10 * 1024 * 1024
IMPORT_MAX_ROWS = 20_000
DATA_UPLOAD_MAX_MEMORY_SIZE = IMPORT_MAX_BYTES
PDF_MAX_ROWS = 2_000
PDF_FONT_PATH = os.environ.get("PDF_FONT_PATH", "")
# Used so that "+91 98765 43210", "098765 43210" and "9876543210" count as the same number.
DEFAULT_COUNTRY_CODE = os.environ.get("DEFAULT_COUNTRY_CODE", "91")
NATIONAL_NUMBER_LENGTH = int(os.environ.get("NATIONAL_NUMBER_LENGTH", "10"))
# An open lead is stagnant when its owner has recorded nothing on it for more than this many days.
STAGNANT_LEAD_DAYS = int(os.environ.get("STAGNANT_LEAD_DAYS", "7"))

# --- Excel copy of the database (reports/excel_sync.py) ---------------------
TESTING = "test" in sys.argv[1:2]
EXCEL_SYNC = env_bool("EXCEL_SYNC", True) and not TESTING
EXCEL_SYNC_DIR = Path(os.environ.get("EXCEL_SYNC_DIR") or BASE_DIR / "excel")
EXCEL_BACKUP_DIR = Path(os.environ.get("EXCEL_BACKUP_DIR") or BASE_DIR / "backups")
EXCEL_LIVE_DIRS = [EXCEL_SYNC_DIR, EXCEL_BACKUP_DIR]  # reports/excel_sync.py refuses to write here during tests
if TESTING:
    # A view under test may write a workbook. Every test process gets its own temporary folder for that.
    if "EXCEL_TEST_DIR" not in os.environ:  # parallel test processes inherit it from the first one, which cleans up
        os.environ["EXCEL_TEST_DIR"] = tempfile.mkdtemp(prefix="sales-tests-")
        atexit.register(shutil.rmtree, os.environ["EXCEL_TEST_DIR"], ignore_errors=True)
    EXCEL_SYNC_DIR = Path(os.environ["EXCEL_TEST_DIR"]) / str(os.getpid()) / "excel"
    EXCEL_BACKUP_DIR = EXCEL_SYNC_DIR.with_name("backups")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"hide_setup_links": {"()": "config.logs.HideSetupLinks"}},
    "formatters": {"server": {"()": "django.utils.log.ServerFormatter", "format": "[{server_time}] {message}", "style": "{"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "filters": ["hide_setup_links"]},
        "server": {"class": "logging.StreamHandler", "filters": ["hide_setup_links"], "formatter": "server"},
    },
    "loggers": {"django": {"handlers": ["console"], "level": "INFO", "propagate": False}, "django.server": {"handlers": ["server"], "level": "INFO", "propagate": False}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
if EXCEL_SYNC:
    LOGGING["formatters"]["dated"] = {"format": "%(asctime)s %(levelname)s %(message)s"}
    LOGGING["handlers"]["excel_sync"] = {
        "class": "logging.FileHandler", "filename": EXCEL_SYNC_DIR / "excel_sync.log", "formatter": "dated", "encoding": "utf-8", "delay": True,
    }
    LOGGING["loggers"]["excel_sync"] = {"handlers": ["console", "excel_sync"], "level": "INFO", "propagate": False}
