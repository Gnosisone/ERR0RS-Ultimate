"""Security tests: only our own pages and local scripts may use the launcher,
and no execution path may skip the safety gate."""
import asyncio
import json
import os
import subprocess
import sys
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from src.security import gate
from src.security.local_access import refusal_reason

ROOT = Path(__file__).resolve().parents[1]
P = 8765
LOCAL = "127.0.0.1"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for var in ("ERRZ_ALLOWED_ORIGINS", "ERR0RS_LAB_MODE", "ERR0RS_LAB_TARGETS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ERR0RS_AUTH_FILE", str(tmp_path / "auth.json"))
    gate._reset_for_testing()
    yield
    gate._reset_for_testing()


@pytest.mark.parametrize("host,origin,site", [
    ("127.0.0.1:8765", None, None),                          # curl / scripts
    ("127.0.0.1:8765", "http://127.0.0.1:8765", None),       # dashboard
    ("127.0.0.1:8765", "http://localhost:8765", "cross-site"),  # arsenal.html
    ("[::1]:8765", None, None),
    ("127.0.0.1:8765", None, "same-origin"),
])
def test_allows_own_pages_and_local_scripts(host, origin, site):
    assert refusal_reason(LOCAL, host, origin, P, site) is None


@pytest.mark.parametrize("peer,host,origin,site", [
    (LOCAL, "127.0.0.1:8765", "https://evil.com", None),
    (LOCAL, "127.0.0.1:8765", "null", None),                  # sandboxed iframe
    (LOCAL, "127.0.0.1:8765", "http://localhost:3000", None),  # other local app
    (LOCAL, "127.0.0.1:8765", "http://127.0.0.1:8765.evil.com", None),
    (LOCAL, "evil.com:8765", "http://evil.com:8765", None),   # DNS rebinding
    (LOCAL, "evil.com:8765", None, None),
    (LOCAL, None, None, None),
    (LOCAL, "127.0.0.1:8765", None, "cross-site"),            # <img src=...>
    (LOCAL, "127.0.0.1:8765", None, "same-site"),
    ("192.168.1.9", "127.0.0.1:8765", None, None),            # LAN, forged Host
])
def test_refuses_everyone_else(peer, host, origin, site):
    assert refusal_reason(peer, host, origin, P, site)


def test_network_access_needs_an_exact_origin(monkeypatch):
    args = ("192.168.1.9", "192.168.1.50:8765", "http://192.168.1.50:8765", P)
    monkeypatch.setenv("ERRZ_ALLOWED_ORIGINS", "*")
    assert refusal_reason(*args)
    monkeypatch.setenv("ERRZ_ALLOWED_ORIGINS", "http://192.168.1.50:8765")
    assert refusal_reason(*args) is None
    assert refusal_reason("192.168.1.9", "192.168.1.50:8765", "https://evil.com", P)


@pytest.fixture
def fake_tools(monkeypatch, tmp_path):
    """Harmless stand-ins, so no test ever sends real scan traffic."""
    for name in ("nmap", "hashcat"):
        f = tmp_path / name
        f.write_text("#!/bin/sh\necho STUB RAN\n")
        f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


def _execute(tool, target):
    from src.core.tool_executor import ToolExecutor
    return asyncio.run(ToolExecutor().run(tool, target, {}))


def test_executor_obeys_gate(fake_tools, monkeypatch):
    r = _execute("nmap", "example.com")
    assert r.status.value == "blocked" and "STUB RAN" not in r.stdout
    monkeypatch.setenv("ERR0RS_LAB_MODE", "1")
    assert "STUB RAN" in _execute("nmap", "127.0.0.1").stdout
    assert _execute("nmap", "example.com").status.value == "blocked"


def test_hash_is_not_treated_as_a_host(fake_tools):
    assert "STUB RAN" in _execute("hashcat", "5d41402abc4b2a76b9719d911017c592").stdout


# ── Real launcher, over real sockets ─────────────────────────────────────

def _free_port():
    with socket.socket() as s:
        s.bind((LOCAL, 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    pytest.importorskip("websockets")
    home, http, ws = tmp_path_factory.mktemp("home"), _free_port(), _free_port()
    env = {k: v for k, v in os.environ.items()
           if k not in ("DISPLAY", "ERRZ_ALLOWED_ORIGINS", "ERRZ_HOST", "ERR0RS_LAB_TARGETS")}
    env.update(HOME=str(home), ERRZ_PORT=str(http), ERRZ_WS_PORT=str(ws),
               ERR0RS_LAB_MODE="0", BROWSER="true",
               ERR0RS_AUTH_FILE=str(home / "auth.json"))
    p = subprocess.Popen([sys.executable, str(ROOT / "src/ui/errorz_launcher.py")],
                         cwd=home, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for port in (http, ws):
            for _ in range(120):
                if p.poll() is not None:
                    pytest.fail("launcher exited during startup")
                try:
                    socket.create_connection((LOCAL, port), 0.5).close()
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                pytest.fail("launcher did not start")
        yield http, ws
    finally:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()


def _post(port, path, body, **headers):
    req = urllib.request.Request(f"http://{LOCAL}:{port}{path}", json.dumps(body).encode(),
                                 {k.replace("_", "-"): v for k, v in headers.items()})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.headers, json.loads(e.read())


@pytest.mark.parametrize("path,body", [
    ("/api/shell", {"cmd": "printf MARKER42"}),
    ("/api/command", {"command": "$ printf MARKER42"}),
])
def test_website_cannot_run_commands_but_dashboard_can(server, path, body):
    http, _ = server
    code, headers, data = _post(http, path, body, Origin="https://evil.com",
                                Content_Type="text/plain")
    assert code == 403 and "MARKER42" not in json.dumps(data)
    assert headers["Access-Control-Allow-Origin"] is None

    own = f"http://localhost:{http}"
    code, headers, data = _post(http, path, body, Origin=own)
    assert code == 200 and "MARKER42" in data["stdout"]
    assert headers["Access-Control-Allow-Origin"] == own

    assert _post(http, path, body)[0] == 200                       # local script
    assert _post(http, path, body, Host="evil.com")[0] == 403      # DNS rebinding


def test_dashboard_page_loads(server):
    with urllib.request.urlopen(f"http://{LOCAL}:{server[0]}/index.html", timeout=10) as r:
        assert r.status == 200


def test_shell_blocks_dangerous_patterns(server, tmp_path):
    victim = tmp_path / "keep"
    victim.mkdir()
    _, _, data = _post(server[0], "/api/shell", {"cmd": f"rm -rf {victim}"})
    assert data["status"] == "blocked" and victim.exists()


def test_websocket_checks_origin_and_gate(server):
    import websockets
    from websockets.exceptions import ConnectionClosed
    http, port = server

    async def first(origin):
        async with websockets.connect(f"ws://{LOCAL}:{port}", origin=origin) as ws:
            return await asyncio.wait_for(ws.recv(), 10)

    async def gated():
        async with websockets.connect(f"ws://{LOCAL}:{port}",
                                      origin=f"http://{LOCAL}:{http}") as ws:
            await ws.recv()
            await ws.send(json.dumps({"type": "run", "command": "scan example.com with nmap"}))
            seen = ""
            while "Blocked by the safety gate" not in seen:
                msg = await asyncio.wait_for(ws.recv(), 10)
                assert "Running:" not in msg
                seen += msg

    with pytest.raises(ConnectionClosed):
        asyncio.run(first("https://evil.com"))
    assert "connected" in asyncio.run(first(f"http://{LOCAL}:{http}"))
    asyncio.run(gated())
