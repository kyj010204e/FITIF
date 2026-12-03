"""Loopback-only HTTP for locally deployed or tunneled FITIF services."""

from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


local_opener = build_opener(ProxyHandler({}), NoRedirect())


def loopback_base(value: str) -> str:
    url = urlsplit(value)
    if (
        url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1", "localhost"}
        or url.username is not None or url.password is not None or not url.port
        or url.path not in {"", "/"} or url.query or url.fragment
    ):
        raise ValueError("Expected a loopback HTTP service address")
    return value.rstrip("/")
