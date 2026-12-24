"""Outgoing POSTs to an address a person typed into the settings.

The name is resolved once, every address it returns must be public, and the connection goes to that
exact address, so a name can't point somewhere else between the check and the request. Redirects are not
followed. TLS is verified against the original host name.
"""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

from .jobs import Permanent


class Unsafe(Permanent, ValueError):
    """The address is not one the service may call."""


def public(ip):
    a = ipaddress.ip_address(ip.split("%")[0])
    if a.version == 6:
        inner = a.ipv4_mapped or a.sixtofour or (ipaddress.ip_address(a.packed[12:]) if a in ipaddress.ip_network("64:ff9b::/96") else None)
        if inner:
            return public(str(inner))
    return a.is_global and not a.is_multicast


def check_url(url):
    """(host, port, path) of an https URL that could be public, or Unsafe. Looks at the text only."""
    try:
        u = urlsplit(url)
        host, port = u.hostname, u.port or 443
    except ValueError:
        raise Unsafe("the address is not a valid URL")
    if u.scheme != "https" or not host:
        raise Unsafe("the address must start with https://")
    if u.username or u.password or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        raise Unsafe("the address can't carry a user name or spaces")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise Unsafe("the address must be public")
    try:
        ok = public(host)
    except ValueError:
        ok = True  # a name; its addresses are checked when it is resolved
    if not ok:
        raise Unsafe("the address must be public")
    return host, port, (u.path or "/") + (f"?{u.query}" if u.query else "")


def resolve(host, port, lookup=socket.getaddrinfo):
    try:
        ips = list(dict.fromkeys(r[4][0] for r in lookup(host, port, type=socket.SOCK_STREAM)))
    except socket.gaierror as e:
        raise ConnectionError(f"{host} can't be resolved") from e
    if not ips or not all(public(ip) for ip in ips):
        raise Unsafe(f"{host} points to an address that is not public")
    return ips[0]


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout, context=None):
        super().__init__(host, port, timeout=timeout, context=context or ssl.create_default_context())
        self._ip = ip

    def connect(self):
        self.sock = self._context.wrap_socket(socket.create_connection((self._ip, self.port), self.timeout), server_hostname=self.host)


def post_json(url, raw, headers=None, timeout=10, lookup=socket.getaddrinfo, connect=_Pinned):
    """POST and return the status. 5xx, 408, 429 and network trouble raise ConnectionError (worth a retry);
    any other answer that is not 2xx is Permanent."""
    host, port, path = check_url(url)
    conn = connect(host, port, resolve(host, port, lookup), timeout)
    try:
        conn.request("POST", path, body=raw, headers={"Content-Type": "application/json", "User-Agent": "patchbay", **(headers or {})})
        status = conn.getresponse().status
    except (OSError, http.client.HTTPException) as e:
        raise ConnectionError(f"{host}: {type(e).__name__}") from e
    finally:
        conn.close()
    if 200 <= status < 300:
        return status
    if status >= 500 or status in (408, 429):
        raise ConnectionError(f"{host} answered {status}")
    raise Permanent(f"{host} answered {status}")
