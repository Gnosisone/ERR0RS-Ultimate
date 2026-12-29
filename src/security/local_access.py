"""
ERR0RS ULTIMATE — Local access guard for the web servers
═══════════════════════════════════════════════════════════════════

Used by the launcher (:8765 and its WebSocket :8766), the Flask dashboard
(:5000) and the FastAPI server (:8000). None has a login, and all can run
tools. Binding to 127.0.0.1 keeps other MACHINES out, but not
other WEBSITES: any page open in the operator's browser can send requests
to 127.0.0.1, because the browser is already on this machine.

Every request must pass three checks:

  1. PEER    Did it come from this machine?
  2. HOST    Did it ask for us by a name we answer to? Blocks DNS
             rebinding, where evil.com is re-pointed at 127.0.0.1.
  3. ORIGIN  If a web page sent it, is that page ours? Browsers set
             Origin themselves, so a malicious page can't forge it.

Local scripts (curl, scripts/test_plan.py) send no Origin and still work.
They already run as a local user, so they gain nothing they didn't have.

To use the dashboard from another device, prefer an SSH tunnel:
    ssh -L 8765:127.0.0.1:8765 -L 8766:127.0.0.1:8766 user@host
Or list the exact dashboard address, which turns on network access
WITHOUT A LOGIN, so only do it on a network you control:
    ERRZ_HOST=192.168.1.50
    ERRZ_ALLOWED_ORIGINS=http://192.168.1.50:8765
"""
from __future__ import annotations

import ipaddress
import os
from typing import Optional, Set
from urllib.parse import urlsplit

_LOOPBACK_NAMES = {"127.0.0.1", "localhost", "::1"}


def _extra_origins() -> Set[str]:
    raw = os.environ.get("ERRZ_ALLOWED_ORIGINS", "")
    found = set()
    for item in raw.split(","):
        item = item.strip().rstrip("/").lower()
        # A bare "*" has no hostname, so it is ignored rather than honoured.
        if item.startswith(("http://", "https://")) and _hostname(item):
            found.add(item)
    return found


def _hostname(url: str) -> Optional[str]:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def remote_access_enabled() -> bool:
    return bool(_extra_origins())


def _is_loopback(peer: str) -> bool:
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def allowed_origins(http_port: int) -> Set[str]:
    return {
        f"http://127.0.0.1:{http_port}",
        f"http://localhost:{http_port}",
        f"http://[::1]:{http_port}",
    } | _extra_origins()


def origin_allowed(origin: str, http_port: int) -> bool:
    return origin.strip().lower() in allowed_origins(http_port)


def refusal_reason(
    peer: str,
    host: Optional[str],
    origin: Optional[str],
    http_port: int,
    fetch_site: Optional[str] = None,
) -> Optional[str]:
    """Return why a request must be refused, or None if it may proceed."""
    if not _is_loopback(peer) and not remote_access_enabled():
        return "remote clients are not allowed (see ERRZ_ALLOWED_ORIGINS)"

    names = _LOOPBACK_NAMES | {_hostname(o) for o in _extra_origins()}
    if not host or _hostname(f"//{host.strip()}") not in names:
        return "unrecognised Host header"

    if origin is not None:
        if not origin_allowed(origin, http_port):
            return "request came from another website"
    elif fetch_site in ("cross-site", "same-site"):
        # Browsers omit Origin on simple GETs (<img>, <script>) but still
        # say where they came from. "same-site" covers other localhost
        # ports, such as a vulnerable lab app on localhost:3000.
        return "request came from another website"

    return None


def protect_fastapi(app, port: int) -> None:
    """Refuse outside requests before they reach any route."""
    from fastapi.responses import JSONResponse

    @app.middleware("http")
    async def _local_only(request, call_next):
        reason = refusal_reason(
            request.client.host if request.client else "",
            request.headers.get("host"), request.headers.get("origin"), port,
            request.headers.get("sec-fetch-site"),
        )
        if reason:
            return JSONResponse({"status": "forbidden", "error": f"Refused: {reason}"}, 403)
        return await call_next(request)
