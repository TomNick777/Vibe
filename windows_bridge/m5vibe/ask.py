"""Shared errors and HTTP redirect protection for subscription voice."""
import urllib.request


class AskError(RuntimeError):
    """Safe to log: messages must never contain URLs, credentials or transcripts."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward native credentials to a redirect target.
