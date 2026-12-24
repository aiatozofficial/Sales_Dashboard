import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
application = get_wsgi_application()

from reports import excel_sync  # noqa: E402  (needs the applications to be loaded)

excel_sync.start()
