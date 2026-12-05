"""Keeps the secret part of password setup links out of the logs: whoever reads it could use the link first."""
import logging
import re

SETUP_LINK = re.compile(r"(/welcome/[^/\s]+/)(?!set-password\b)[^/\s\"'?]+")


class HideSetupLinks(logging.Filter):
    def filter(self, record):
        text = record.getMessage()
        hidden = SETUP_LINK.sub(r"\1[hidden]", text)
        if hidden != text:
            record.msg, record.args = hidden, None
        return True
