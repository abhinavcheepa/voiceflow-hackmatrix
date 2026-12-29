"""Outgoing connections go only to the services this app uses. A broken or planted library cannot send data elsewhere.

The pages a shop asks its agent to read can be anywhere: site_fetch checks those itself, inside anywhere().
"""

import contextlib
import ipaddress
import logging
import os
import socket
from collections import Counter
from contextvars import ContextVar
from urllib.parse import urlsplit

log = logging.getLogger("voiceflow.egress")

# A name also covers everything under it. More: EGRESS_ALLOW=host1,host2. All open again: EGRESS=off.
KNOWN = (
    "sarvam.ai", "groq.com", "nvidia.com", "cartesia.ai", "vapi.ai", "plivo.com", "speech.platform.bing.com",  # talking
    "accounts.google.com", "oauth2.googleapis.com", "api.brevo.com", "api.razorpay.com",  # login, email, payment
    "graph.facebook.com", "fbsbx.com",  # WhatsApp by Meta
    "fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com", "push.apple.com",  # notifications
    "huggingface.co", "hf.co", "github.com", "githubusercontent.com", "pytorch.org", "storage.googleapis.com",  # model files
)
refused: Counter = Counter()  # host -> times, since the last restart
_open: ContextVar[bool] = ContextVar("egress_open", default=False)
_lookup = socket.getaddrinfo


@contextlib.contextmanager
def anywhere():
    token = _open.set(True)
    try:
        yield
    finally:
        _open.reset(token)


def _from_settings() -> set[str]:
    """Services named in the settings by their address, such as WA_BRIDGE_URL."""
    named = {urlsplit(v).hostname for v in os.environ.values() if v.startswith(("http://", "https://", "ws://", "wss://"))}
    return {h for h in named if h} | {h.strip().lower() for h in os.getenv("EGRESS_ALLOW", "").split(",") if h.strip()}


def allowed(host) -> bool:
    name = (host.decode("ascii", "replace") if isinstance(host, bytes) else str(host or "")).lower().rstrip(".")
    if not name or "." not in name or name.endswith((".internal", ".local", ".localhost")):
        return True  # this computer or its own network
    try:
        ipaddress.ip_address(name)
        return True  # shortcut: only names are checked, an address typed as numbers needs a firewall outside the app
    except ValueError:
        return any(name == known or name.endswith("." + known) for known in (*KNOWN, *_from_settings()))


def _checked(host, *args, **kwargs):
    if not _open.get() and not allowed(host):
        refused[str(host)] += 1
        log.error("outgoing connection refused: %s (add it to EGRESS_ALLOW if it is wanted)", host)
        raise socket.gaierror(socket.EAI_NONAME, "this host is not on the list of allowed services")
    return _lookup(host, *args, **kwargs)


def guard() -> None:
    if os.getenv("EGRESS", "").strip().lower() != "off":
        socket.getaddrinfo = _checked  # every http and websocket library asks here first
