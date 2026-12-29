"""Every path that can start a tool must obey the safety gate, and all three
web servers must refuse other websites."""
import asyncio
import os

import pytest

from src.security import gate
from src.security.authorization import target_in_scope
from src.security.gate import check_command

EVIL = {"Origin": "https://evil.com"}


@pytest.fixture(autouse=True)
def _lab(monkeypatch, tmp_path):
    """Lab mode on, plus a harmless fake nmap that records being run."""
    monkeypatch.delenv("ERRZ_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("ERR0RS_LAB_TARGETS", raising=False)
    monkeypatch.setenv("ERR0RS_LAB_MODE", "1")
    monkeypatch.setenv("ERR0RS_AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setenv("HOME", str(tmp_path))
    stub = tmp_path / "nmap"
    stub.write_text(f"#!/bin/sh\necho \"$@\" >> {tmp_path}/ran\necho STUB RAN\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    gate._reset_for_testing()
    yield
    gate._reset_for_testing()


@pytest.fixture
def ran(tmp_path):
    return lambda: (tmp_path / "ran").exists()


@pytest.mark.parametrize("cmd", [
    "nmap 10.0.0.5", "nmap 192.168.1.0/24", "nmap 10.0.0.1-50", "nmap ::1",
    "nmap --version", "nmap -h", "apt install nmap", "ls -la",
    "git clone https://github.com/a/b",
    "ffuf -u http://localhost:3000/FUZZ -w /usr/share/wordlists/dirb/common.txt",
    "gobuster dir -u http://10.0.0.5 -w list.txt -x php,html,txt",
    "nmap -sV 10.0.0.5 -oN scan.nmap",
])
def test_command_allowed(cmd):
    assert check_command(cmd).allowed, check_command(cmd).reason


@pytest.mark.parametrize("cmd", [
    "nmap example.com", "sudo nmap example.com", "timeout 5 nmap example.com",
    "echo hi | nmap 8.8.8.8", "ls; nmap example.com",
    "nmap 10.0.0.5 example.com",               # one allowed host, one not
    "nmap 10.0.0.0/1",                         # range spills out of the lab
    "nmap http://localhost:80@example.com",    # really example.com
    "nmap 2001:4860::8888",
    "nmap myserver",                           # can't tell, so refuse
    "rm -rf /tmp/x",
])
def test_command_blocked(cmd):
    assert not check_command(cmd).allowed


@pytest.mark.parametrize("target,scope,expected", [
    ("10.0.0.1", "10.0.0.1", True),
    ("10.0.0.15", "10.0.0.1", False),
    ("example.com.evil.org", "example.com", False),
    ("http://example.com/login", "example.com", True),
    ("10.20.30.7", "10.20.30.0/24", True),
    ("10.20.31.7", "10.20.30.0/24", False),
    ("https://acme.com/app/1", "https://acme.com/app", True),
    ("https://acme.com/app2", "https://acme.com/app", False),
])
def test_authorization_covers_whole_hosts_only(target, scope, expected):
    assert target_in_scope(target, scope) is expected


def test_phoenix(ran):
    from src.core.phoenix_bridge import run_tool
    assert not run_tool("nmap", ["example.com"]).success and not ran()


def test_operator(ran):
    from src.core.operator import get_operator
    out = get_operator()._run_tool("nmap", [], "example.com")
    assert out["status"] == "blocked" and not ran()


def test_desktop_terminal():
    from src.tools.terminal_bridge import spawn_terminal_with_command
    assert spawn_terminal_with_command("nmap example.com", "nmap")["status"] == "blocked"


@pytest.mark.parametrize("module,cls", [
    ("src.core.recon_engine", "ReconEngine"), ("src.core.agent", "PentestAgent"),
])
def test_engines_refuse_to_start(module, cls):
    import importlib
    events = []
    engine = getattr(importlib.import_module(module), cls)(broadcast_fn=events.append)
    state = engine.start("example.com")
    assert engine._thread is None and not state.running
    assert events[0]["type"] == "error"


def test_agent_command_cannot_wander(ran):
    from src.core.agent import _run_tool
    assert _run_tool("nmap example.com", 5, lambda e: None, target="10.0.0.5") == ""
    assert not ran()
    assert "STUB RAN" in _run_tool("nmap 10.0.0.5", 5, lambda e: None, target="10.0.0.5")


def test_flask_dashboard():
    pytest.importorskip("flask_socketio")
    from src.ui.dashboard.app import create_app
    app, _ = create_app(port=5000)
    own  = {"Host": "127.0.0.1:5000", "Origin": "http://127.0.0.1:5000"}
    evil = {"Host": "127.0.0.1:5000", **EVIL}
    http = app.test_client()
    assert http.get("/api/health", headers=own).status_code == 200
    assert http.get("/api/health", headers=evil).status_code == 403
    assert http.get("/api/health", headers={"Host": "evil.com"}).status_code == 403
    live = "/socket.io/?EIO=4&transport=polling"
    assert http.get(live, headers=own).status_code == 200
    assert http.get(live, headers=evil).status_code == 400


def test_fastapi_server():
    httpx = pytest.importorskip("httpx")
    from fastapi import FastAPI
    from src.security.local_access import protect_fastapi
    app = FastAPI()
    protect_fastapi(app, 8000)

    @app.post("/run")
    def run():
        return {"ok": True}

    async def status(headers, peer="127.0.0.1"):
        transport = httpx.ASGITransport(app=app, client=(peer, 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c:
            return (await c.post("/run", headers=headers)).status_code

    assert asyncio.run(status({})) == 200
    assert asyncio.run(status(EVIL)) == 403
    assert asyncio.run(status({}, peer="192.168.1.9")) == 403


def test_fastapi_server_is_local_by_default():
    import inspect
    import main
    assert inspect.signature(main.start_api).parameters["host"].default == "127.0.0.1"
    assert "protect_fastapi(app, port)" in inspect.getsource(main.start_api)
