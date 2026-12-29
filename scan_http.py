"""HTTP for scan.py: talk to the configured backend and nothing else (stdlib only).

urllib follows redirects to any host, and even from https to http. A response decides what
the owner is asked to sign, so it must come from the server the user configured.
"""
import ipaddress
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional, Tuple

DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> Tuple[str, str, Optional[int]]:
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port or DEFAULT_PORTS.get(parts.scheme)
    except ValueError:  # a malformed port matches nothing
        port = -1
    return parts.scheme, (parts.hostname or "").lower(), port


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only within the same scheme, host and port."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        # Parsers disagree about where the host ends in a URL with a backslash or a user name.
        odd = "\\" in newurl or "@" in urllib.parse.urlsplit(newurl).netloc
        if odd or _origin(newurl) != _origin(req.full_url):
            scheme, host, port = _origin(newurl)
            raise urllib.error.URLError(f"refused a redirect to another server ({scheme}://{host!r}:{port}); "
                                        "set AGENT_SCAN_API_BASE to the final address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(req: urllib.request.Request, timeout: float) -> Any:
    """urlopen with SameOriginRedirect; proxies from the environment still apply."""
    return urllib.request.build_opener(SameOriginRedirect).open(req, timeout=timeout)


def is_unprotected(base: str) -> bool:
    """True for plain http to another machine: anyone on the way can read and change it."""
    parts = urllib.parse.urlsplit(base)
    host = (parts.hostname or "").lower()
    if parts.scheme != "http" or host == "localhost" or host.endswith(".localhost"):
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True
