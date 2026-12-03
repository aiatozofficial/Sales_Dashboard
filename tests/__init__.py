import logging

# Refused requests are expected here; their tracebacks would bury real failures.
logging.getLogger("django.request").setLevel(logging.CRITICAL)
