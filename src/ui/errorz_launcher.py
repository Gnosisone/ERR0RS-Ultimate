#!/usr/bin/env python3
"""
ERR0RS ULTIMATE — Main Launcher v3.0
WebSocket live terminal + HTTP API + inline education + interactive PTY

What's new in v3.0:
  - WebSocket /ws/terminal  → live streaming process output
  - Interactive stdin       → type INTO running tools from browser
  - Inline education        → [ERR0RS] annotations on scan results
  - Intent parser           → natural language → execute+teach mode
  - HTTP fallback           → all v2.1 endpoints still work

Author: Gary Holden Schneider (Eros) | GitHub: Gnosisone
"""

import os, sys, json, time, asyncio, threading, subprocess, webbrowser, re, logging
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

# ── Logging — /tmp/err0rs_live.log + console ──────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="[ERR0RS] %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler("/tmp/err0rs_live.log", mode="a"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("err0rs")

# ── Ensure repo root is always on sys.path regardless of cwd ─────────────────
_REPO_ROOT = str(Path(__file__).resolve().parent.parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ── UTF-8 stdout/stderr (fixes Windows cp1252 charmap errors) ─────────────
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# ── Language Expansion Layer ──────────────────────────────────────────────
try:
    from src.core.language_layer import (
        ROUTE_TEACH_TRIGGERS, ROUTE_TOOL_MAP, BARE_TOOLS,
        SOC_TRIGGERS, REPORT_TRIGGERS, STATUS_TRIGGERS,
        ROCKETGOD_TRIGGERS, BADUSB_TRIGGERS, OLLAMA_TRIGGERS, MCP_TRIGGERS,
        PURPLE_TEAM_TRIGGERS, RAG_TRIGGERS,
        classify_command, resolve_tool_alias, get_soc_action,
    )
    _LANG_LOADED = True
    print("[ERR0RS] Language expansion layer loaded")
except ImportError as _le:
    _LANG_LOADED = False
    PURPLE_TEAM_TRIGGERS = []
    RAG_TRIGGERS = []
    print(f"[ERR0RS] Language layer fallback: {_le}")

ROOT_DIR = Path(__file__).resolve().parents[2]
UI_DIR   = Path(__file__).resolve().parent / "web"
SRC_DIR  = ROOT_DIR / "src"

# Only the repo ROOT goes on sys.path, so packages resolve under their proper
# `src.*` names and nothing else. Putting src/ ITSELF on the path (the old
# behavior) made every package under src/ importable under a SECOND bare name
# too (e.g. `education_new.teach_engine` AND `src.education_new.teach_engine`),
# which Python treats as two distinct modules. That dual namespace is what
# caused the teach engine to execute twice at boot (the doubled "lessons
# loaded" log lines) and is a latent split-state hazard. All formerly-bare
# imports (`from core.models ...`, `from tools.module_registry ...`) have been
# converted to `src.`-prefixed form, so src/ no longer needs to be on the path.
if str(ROOT_DIR) not in sys.path: sys.path.insert(0, str(ROOT_DIR))

# ── Integration adapter — fixes module registry + wires all 25 tool entry points
try:
    from src.tools.integration_adapter import patch_registry
    patch_registry()
except Exception:
    # Legacy fallback: bare import (only resolves if src/ is on sys.path,
    # which it no longer is by default — kept for non-standard launch dirs).
    try:
        from tools.integration_adapter import patch_registry
        patch_registry()
    except Exception as _ia_e:
        print(f"[ERR0RS] Integration adapter warning: {_ia_e}")

HOST     = os.getenv("ERRZ_HOST", "127.0.0.1")
HTTP_PORT = int(os.getenv("ERRZ_PORT",    "8765"))
WS_PORT   = int(os.getenv("ERRZ_WS_PORT", "8766"))

# ── Security — not wrapped in try/except on purpose. If these can't load,
#    the launcher must not start, because it would run commands unguarded.
from src.security.gate import check_command, gate_target
from src.security.local_access import (
    origin_allowed, refusal_reason, remote_access_enabled,
)

# ── Framework import ──────────────────────────────────────────────────────────
try:
    from src.core.tool_executor import ToolExecutor
    from src.ai.natural_language import NaturalLanguageInterface
    FRAMEWORK_LOADED = True
    print("[ERR0RS] Framework loaded")
except Exception as e:
    FRAMEWORK_LOADED = False
    print(f"[ERR0RS] Framework dev mode: {e}")

# ── Live terminal engine ──────────────────────────────────────────────────────
try:
    from src.core.live_terminal import LiveProcess, parse_intent, build_command
    LIVE_TERMINAL = True
    print("[ERR0RS] Live terminal engine ready")
except Exception as e:
    LIVE_TERMINAL = False
    print(f"[ERR0RS] Live terminal unavailable: {e}")

# ── Smart Wizard ──────────────────────────────────────────────────────────────
try:
    from src.core.smart_wizard import detect_wizard, build_wizard_response, apply_target
    WIZARD_ENGINE = True
    print("[ERR0RS] Smart Wizard engine ready")
except Exception as e:
    WIZARD_ENGINE = False
    print(f"[ERR0RS] Smart Wizard unavailable: {e}")

# ── Terminal Bridge — OS terminal spawner + tool anatomy panel ───────────────
try:
    from src.tools.terminal_bridge import (
        get_tool_panel_data,
        load_registry as load_tool_registry,
        spawn_terminal_with_command,
        build_command_from_flags,
        get_preset_command,
    )
    TERMINAL_BRIDGE = True
    print("[ERR0RS] Terminal Bridge v2.0 ready — OS terminal launcher active")
except Exception as e:
    TERMINAL_BRIDGE = False
    print(f"[ERR0RS] Terminal Bridge unavailable: {e}")

# ── Hailo-10H NPU Integration ──────────────────────────────────────────────────
try:
    from src.ai.hailo_npu import (
        handle_hailo_request, hailo_available,
        hailo_status_line, HailoDetector
    )
    HAILO_ENGINE = True
    _hailo_status = hailo_status_line()
    print(f"[ERR0RS] Hailo NPU: {_hailo_status}")
except Exception as e:
    HAILO_ENGINE = False
    print(f"[ERR0RS] Hailo NPU unavailable: {e}")

# ── Flipper Zero Studio ───────────────────────────────────────────────────────
try:
    from src.tools.badusb_studio.flipper_studio import handle_flipper_request
    FLIPPER_ENGINE = True
    print("[ERR0RS] Flipper Zero Studio ready")
except Exception as e:
    FLIPPER_ENGINE = False
    print(f"[ERR0RS] Flipper Studio unavailable: {e}")

# ── ERR0RS Native Brain (replaces mr7 entirely — 100% local) ─────────────────
try:
    from src.ai.errz_brain import handle_brain_request, auto_route, BRAIN_MODES
    BRAIN_ENGINE = True
    print("[ERR0RS] Native AI Brain ready — 5 modes, zero cloud dependency")
except Exception as e:
    BRAIN_ENGINE = False
    print(f"[ERR0RS] Brain engine unavailable: {e}")

# ── BAS Engine ────────────────────────────────────────────────────────────────
try:
    from src.tools.breach.bas_engine import handle_bas_request
    BAS_ENGINE = True
    print("[ERR0RS] BAS engine ready")
except Exception as e:
    BAS_ENGINE = False
    print(f"[ERR0RS] BAS engine unavailable: {e}")

# ── Post-Exploitation Suite ───────────────────────────────────────────────────
try:
    from src.tools.postex.postex_module import run_postex
    from src.tools.postex.privesc_module import run_privesc
    from src.tools.postex.lateral_movement import run_lateral
    POSTEX_ENGINE = True
    print("[ERR0RS] Post-exploitation suite ready")
except Exception as e:
    POSTEX_ENGINE = False
    print(f"[ERR0RS] Post-exploitation suite unavailable: {e}")

# ── Wireless Attack Module ────────────────────────────────────────────────────
try:
    from src.tools.wireless.wireless_module import run_wireless
    WIRELESS_ENGINE = True
    print("[ERR0RS] Wireless module ready")
except Exception as e:
    WIRELESS_ENGINE = False
    print(f"[ERR0RS] Wireless module unavailable: {e}")

# ── Social Engineering Module ─────────────────────────────────────────────────
try:
    from src.tools.social.social_module import run_social
    SOCIAL_ENGINE = True
    print("[ERR0RS] Social engineering module ready")
except Exception as e:
    SOCIAL_ENGINE = False
    print(f"[ERR0RS] Social engineering module unavailable: {e}")

# ── Cloud Security Module ─────────────────────────────────────────────────────
try:
    from src.tools.cloud.cloud_module import run_cloud
    CLOUD_ENGINE = True
    print("[ERR0RS] Cloud security module ready")
except Exception as e:
    CLOUD_ENGINE = False
    print(f"[ERR0RS] Cloud security module unavailable: {e}")

# ── CTF Solver ────────────────────────────────────────────────────────────────
try:
    from src.tools.ctf.ctf_solver import run_ctf
    CTF_ENGINE = True
    print("[ERR0RS] CTF Solver ready")
except Exception as e:
    CTF_ENGINE = False
    print(f"[ERR0RS] CTF Solver unavailable: {e}")

# ── OPSEC Mode ────────────────────────────────────────────────────────────────
try:
    from src.tools.opsec.opsec_module import run_opsec
    OPSEC_ENGINE = True
    print("[ERR0RS] OPSEC mode ready")
except Exception as e:
    OPSEC_ENGINE = False
    print(f"[ERR0RS] OPSEC mode unavailable: {e}")

# ── Phoenix-OS Bridge — 2079 BlackArch tools ─────────────────────────────────
_PHOENIX_ROOT = "/home/kali/Phoenix-OS"
if _PHOENIX_ROOT not in sys.path:
    sys.path.insert(0, _PHOENIX_ROOT)
try:
    from src.core.phoenix_bridge import (
        bridge_status as phoenix_bridge_status,
        get_all_tools as phoenix_get_all_tools,
        search_tools as phoenix_search_tools,
        run_tool as phoenix_run_tool,
        get_juice_shop_killchain,
        discover_blackarch_tools,
        JUICE_SHOP_TARGET,
    )
    PHOENIX_BRIDGE = True
    _pb_status = phoenix_bridge_status()
    print(f"[ERR0RS] Phoenix Bridge: {_pb_status['status']} | {_pb_status['total_tools']} tools")
except Exception as e:
    PHOENIX_BRIDGE = False
    print(f"[ERR0RS] Phoenix Bridge unavailable: {e}")

# ── Live Narrator Engine ──────────────────────────────────────────────────────
try:
    from src.core.narrator import narrator, narrate_tool, narrate_finding, narrate_phase, tell as narrate
    NARRATOR = True
    print("[ERR0RS] Live Narrator ready — operator feed active")
except Exception as _ne:
    NARRATOR = False
    narrator = None
    def narrate_tool(t, tgt=""): pass
    def narrate_finding(w, where="", why=""): pass
    def narrate_phase(p, tgt=""): pass
    def narrate(m, **kw): pass
    print(f"[ERR0RS] Narrator unavailable: {_ne}")

# ── Conversation Engine ──────────────────────────────────────────────────────
try:
    from src.core.conversation_engine import get_engine as _get_conv_engine, is_conversational
    CONV_ENGINE = _get_conv_engine()
    print("[ERR0RS] Conversation Engine ready — streaming LLM chat active")
except Exception as _ce:
    CONV_ENGINE = None
    def is_conversational(t): return False
    print(f"[ERR0RS] Conversation Engine unavailable: {_ce}")

# ── Autonomous Agent ──────────────────────────────────────────────────────────
try:
    from src.core.agent import PentestAgent, GOALS
    AGENT_AVAILABLE = True
    print("[ERR0RS] 🤖 Autonomous Agent ready — ReAct loop active")
except Exception as _ae:
    AGENT_AVAILABLE = False
    print(f"[ERR0RS] Agent unavailable: {_ae}")
_active_agent = None

# ── Autonomous Recon Engine ───────────────────────────────────────────────────
try:
    from src.core.recon_engine import ReconEngine
    RECON_ENGINE_AVAILABLE = True
    print("[ERR0RS] 🔍 Autonomous Recon Engine ready — passive + active + web + vuln")
except Exception as _re:
    RECON_ENGINE_AVAILABLE = False
    print(f"[ERR0RS] Recon Engine unavailable: {_re}")
_active_recon = None

# ── AI Threat Detection ───────────────────────────────────────────────────────
try:
    from src.core.threat_detection import ThreatDetector
    THREAT_DETECTION_AVAILABLE = True
    print("[ERR0RS] 🛡️  AI Threat Detection ready — 8 threat signatures, MITRE mapped")
except Exception as _td:
    THREAT_DETECTION_AVAILABLE = False
    print(f"[ERR0RS] Threat Detection unavailable: {_td}")
_threat_detector = None
_killchain_running = False   # guard: only one Juice Shop kill chain runs at a time

# ── Zero-Day Training ─────────────────────────────────────────────────────────
try:
    from src.core.zeroday_training import handle_zeroday_command, ZeroDayTrainer
    ZERODAY_AVAILABLE = True
    print("[ERR0RS] 💀 Zero-Day Training Module ready — 6 research methodology lessons")
except Exception as _zd:
    ZERODAY_AVAILABLE = False
    print(f"[ERR0RS] Zero-Day Training unavailable: {_zd}")

# ── Blue Team Toolkit ──────────────────────────────────────────────────────────
try:
    from src.security.blue_team import (
        handle_blue_team_request, auto_harden, generate_report, pcap_interpreter
    )
    BLUE_TEAM_ENGINE = True
    print("[ERR0RS] Blue Team toolkit ready — auto_harden / generate_report / pcap_interpreter")
except Exception as e:
    BLUE_TEAM_ENGINE = False
    print(f"[ERR0RS] Blue Team toolkit unavailable: {e}")

# ── Campaign Manager ───────────────────────────────────────────────────────────
try:
    from src.orchestration.campaign_manager import campaign_mgr, handle_campaign_command
    CAMPAIGN_ENGINE = True
    print("[ERR0RS] Campaign Manager ready")
except Exception as e:
    CAMPAIGN_ENGINE = False
    print(f"[ERR0RS] Campaign Manager unavailable: {e}")

# ── Auto Kill Chain ────────────────────────────────────────────────────────────
try:
    from src.orchestration.auto_killchain import handle_killchain_command, AutoKillChain
    KILLCHAIN_ENGINE = True
    print("[ERR0RS] Auto Kill Chain ready")
except Exception as e:
    KILLCHAIN_ENGINE = False
    print(f"[ERR0RS] Auto Kill Chain unavailable: {e}")

# ── Professional Reporter ──────────────────────────────────────────────────────
try:
    from src.reporting.pro_reporter import handle_report_command, ProReporter, reporter
    PRO_REPORTER = True
    print("[ERR0RS] Professional Reporter ready")
except Exception as e:
    PRO_REPORTER = False
    print(f"[ERR0RS] Professional Reporter unavailable: {e}")

# ── Credential Engine ──────────────────────────────────────────────────────────
try:
    from src.tools.credentials.credential_engine import cred_engine, CredentialEngine
    CRED_ENGINE = True
    print("[ERR0RS] Credential Engine ready")
except Exception as e:
    CRED_ENGINE = False
    cred_engine = None
    print(f"[ERR0RS] Credential Engine unavailable: {e}")

# ── Social Engineering Engine ──────────────────────────────────────────────────
try:
    from src.tools.se_engine.se_engine import handle_se_command, SocialEngineeringEngine
    SE_ENGINE = True
    print("[ERR0RS] Social Engineering Engine ready")
except Exception as e:
    SE_ENGINE = False
    print(f"[ERR0RS] SE Engine unavailable: {e}")

# ── AI Threat Intelligence Engine ─────────────────────────────────────────────
try:
    from src.tools.threat.ai_threat_engine import handle_ai_threat_command
    AI_THREAT_ENGINE = True
    print("[ERR0RS] AI Threat Intel Engine ready")
except Exception as e:
    AI_THREAT_ENGINE = False
    print(f"[ERR0RS] AI Threat Engine unavailable: {e}")

# ── Compliance Mapper ─────────────────────────────────────────────────────────
try:
    from src.tools.threat.compliance_mapper import handle_compliance_request
    COMPLIANCE_ENGINE = True
    print("[ERR0RS] Compliance mapper ready")
except Exception as e:
    COMPLIANCE_ENGINE = False
    print(f"[ERR0RS] Compliance mapper unavailable: {e}")

# ── Teach engine ─────────────────────────────────────────────────────────────
try:
    from src.education.teach_engine import handle_teach_request, find_lesson
    # Also load the expanded core teach engine
    from src.core.teach_engine import format_lesson as _core_format, lookup as _core_lookup, list_topics as _core_list_topics
    TEACH_ENGINE = True
    TEACH_TOPIC_COUNT = len(_core_list_topics())
    print("[ERR0RS] Teach engine ready")
except Exception as e:
    TEACH_ENGINE = False
    TEACH_TOPIC_COUNT = 0
    print(f"[ERR0RS] Teach engine unavailable: {e}")

# ── Flipper Zero Evolution Engine ─────────────────────────────────────────────
try:
    from src.tools.flipper.flipper_evolution import (
        run_flipper_evolution, FlipperEvolution, EVOLUTION_LEVELS, FLIPPER_WIZARD_MENU
    )
    _flipper_evo = FlipperEvolution()
    FLIPPER_ENGINE = True
    print("[ERR0RS] Flipper Evolution Engine ready — plug in your Flipper to evolve it!")

    def _flipper_cb(step):
        print(f"[ERR0RS] FLIPPER [{step.status.upper()}] {step.name}  +{step.xp_reward} XP")

    def start_flipper_watcher(poll_interval: int = 5):
        """
        Start the background Flipper auto-evolve watcher.
        Called explicitly by the server after boot — NOT at import time.
        Set env var FLIPPER_WATCH=1 to auto-start, or call this function manually.
        """
        import threading as _threading
        _ft = _threading.Thread(
            target=_flipper_evo.auto_evolve_on_connect,
            kwargs={"poll_interval": poll_interval, "callback": _flipper_cb},
            daemon=True, name="flipper-watcher"
        )
        _ft.start()
        print(f"[ERR0RS] Flipper watcher started (polling every {poll_interval}s)")

    # Only auto-start watcher if explicitly opted in via env var
    if os.environ.get("FLIPPER_WATCH", "0") == "1":
        start_flipper_watcher()

except Exception as e:
    FLIPPER_ENGINE = False
    start_flipper_watcher = None
    print(f"[ERR0RS] Flipper Evolution Engine unavailable: {e}")

# ── Active listener/server processes (payload studio auto-spin-up) ─────────────
_ACTIVE_SERVERS: dict = {}  # type → subprocess.Popen

# ── websockets library ────────────────────────────────────────────────────────
try:
    import websockets
    WEBSOCKETS_OK = True
except ImportError:
    WEBSOCKETS_OK = False
    print("[ERR0RS] websockets not installed — run: pip3 install websockets")

# Active processes registry: session_id → LiveProcess
_active_processes = {}
_ws_clients       = {}   # session_id → websocket
_active_demos     = {}   # session_id → DemoState (interactive teach demos)

def ws_broadcast(msg_type: str, data: str, extra: dict = None):
    """Push a message to ALL connected WebSocket clients immediately."""
    if not _ws_clients:
        return
    payload = {"type": msg_type, "data": data}
    if extra:
        payload.update(extra)
    raw = json.dumps(payload)
    import asyncio as _aio
    dead = []
    for sid, client in list(_ws_clients.items()):
        try:
            # Schedule the coroutine on the client's event loop
            future = asyncio.run_coroutine_threadsafe(client.send(raw), _WS_LOOP)
            future.result(timeout=2)
        except Exception:
            dead.append(sid)
    for sid in dead:
        _ws_clients.pop(sid, None)

# WS event loop reference — set when WS server starts
_WS_LOOP = None

# ═══════════════════════════════════════════════════════════════════════════
# SHELL UTILITIES
# ═══════════════════════════════════════════════════════════════════════════

def run_shell(cmd: str, timeout: int = 60, tool: str = "shell", target: str = "") -> dict:
    """Run a shell command. Pass tool + target when it attacks something, so
    the safety gate can check authorization and not just dangerous patterns."""
    gate = check_command(cmd, tool=tool, target=gate_target(tool, target))
    if not gate.allowed:
        return {"stdout": "", "stderr": gate.reason, "error": gate.reason,
                "returncode": -1, "command": cmd, "status": "blocked"}
    try:
        result = subprocess.run(cmd, shell=True, capture_output=True,
                                text=True, timeout=timeout)
        return {"stdout": result.stdout, "stderr": result.stderr,
                "returncode": result.returncode, "command": cmd,
                "status": "success" if result.returncode == 0 else "error"}
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": f"Timed out after {timeout}s",
                "returncode": -1, "command": cmd, "status": "timeout"}
    except Exception as e:
        return {"stdout": "", "stderr": str(e),
                "returncode": -1, "command": cmd, "status": "error"}


def run_tool_async(tool: str, target: str, params: dict) -> dict:
    async def _run():
        executor = ToolExecutor()
        result   = await executor.run(tool, target, params)
        return {"tool": result.tool_name, "command": result.command,
                "status": result.status.value, "stdout": result.stdout,
                "stderr": result.stderr, "returncode": result.return_code,
                "duration_ms": result.duration_ms, "findings": result.findings,
                "error": result.error}
    try:
        loop = asyncio.new_event_loop()
        return loop.run_until_complete(_run())
    except Exception as e:
        return {"status": "error", "error": str(e), "tool": tool}
    finally:
        loop.close()


def query_ollama(prompt: str) -> dict:
    import urllib.request, os
    # Pi-aware model selection
    _m = os.getenv("OLLAMA_MODEL", "")
    if not _m:
        try:
            with open("/proc/cpuinfo") as f:
                # Pi 5 verified — gemma3:1b is the only local model that
                # completes RAG-augmented teach reliably on Pi 5 CPU
                # (see docs/STRESS_TESTS/FINDINGS_2026-05-20.md).
                # Desktop hosts get qwen-coder for higher quality.
                _m = "gemma3:1b" if "Raspberry Pi" in f.read() else "qwen2.5-coder:32b"
        except Exception:
            _m = "qwen2.5-coder:32b"
    try:
        body = json.dumps({"model": _m,
            "prompt": f"You are ERR0RS, an AI penetration testing assistant. {prompt}",
            "stream": False}).encode()
        req = urllib.request.Request("http://localhost:11434/api/generate",
            data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
            return {"stdout": data.get("response", ""), "status": "success", "source": "ollama"}
    except Exception as e:
        return {"stdout": (
            f"[ERR0RS] Ollama offline: {e}\n\n"
            "Built-in lessons (no Ollama needed):\n"
            "  teach me sqlmap    teach me nmap      teach me gobuster\n"
            "  teach me hydra     teach me metasploit teach me hashcat\n"
            "  teach me nikto     teach me nuclei     teach me privesc\n"
            "  teach me xss       teach me burp suite teach me wireshark\n\n"
            "Shell: $ whoami | $ nmap -sV target | use --teach flag for inline education"
        ), "status": "error", "source": "ollama"}


# ═══════════════════════════════════════════════════════════════════════════
# COMMAND ROUTER  (HTTP path — non-streaming fallback)
# ═══════════════════════════════════════════════════════════════════════════

def route_command(cmd: str) -> dict:
    lower = cmd.lower().strip()

    # ── WIZARD ENGINE — intercept vague commands first ────────────────────
    if WIZARD_ENGINE:
        wizard_key = detect_wizard(cmd)
        if wizard_key:
            wizard = build_wizard_response(wizard_key)
            if wizard:
                return {"status": "wizard", **wizard}

    # ── Use Language Layer classifier if available ────────────────────────
    _teach_triggers  = ROUTE_TEACH_TRIGGERS if _LANG_LOADED else [
        "teach me","how do i","how to use","how does","explain","what is","what are",
        "tell me about","how do you use","learn","help me learn","show me how","guide me",
        "tutorial","how to","walk me through","i want to learn","how can i use"]
    _bare_tools      = BARE_TOOLS if _LANG_LOADED else [
        "sqlmap","nikto","gobuster","hydra","hashcat","aircrack","nuclei",
        "subfinder","metasploit","meterpreter","wireshark","burp","burp suite",
        "privilege escalation","privesc","xss","sql injection","sqli","nmap"]
    _tool_map        = ROUTE_TOOL_MAP if _LANG_LOADED else {
        "nmap":"nmap","scan":"nmap","nikto":"nikto","gobuster":"gobuster",
        "dirbust":"gobuster","sqlmap":"sqlmap","sqli":"sqlmap",
        "hydra":"hydra","brute":"hydra","subfinder":"subfinder",
        "subdomain":"subfinder","nuclei":"nuclei","amass":"amass",
        "metasploit":"metasploit","msf":"metasploit","hashcat":"hashcat","crack":"hashcat"}
    _report_triggers = REPORT_TRIGGERS if _LANG_LOADED else ["report","generate report","debrief"]
    _status_triggers = STATUS_TRIGGERS if _LANG_LOADED else ["status","sysinfo","uname","whoami"]
    _rg_triggers     = ROCKETGOD_TRIGGERS if _LANG_LOADED else [
        "rocketgod","hackrf","rf jammer","jammer","protopirate",
        "rolling code","keyfob","sub file","subghz scan","wigle",
        "wardriv","radio scanner","keeloq","flipper sd","rg toolbox"]
    _bu_triggers     = BADUSB_TRIGGERS if _LANG_LOADED else [
        "flipper","badusb","ducky","duckyscript","reverse shell",
        "evil portal","captive portal","sd card","generate script"]
    _ollama_triggers = OLLAMA_TRIGGERS if _LANG_LOADED else ["ollama","models","ai status"]
    _mcp_triggers    = MCP_TRIGGERS    if _LANG_LOADED else ["mcp","kali tools"]

    # ── Teach / Learn / Explain ───────────────────────────────────────────
    if any(t in lower for t in _teach_triggers):
        # Extract topic (everything after "teach me", "explain", "what is", etc.)
        import re as _re
        topic_match = _re.search(
            r'(?:teach me|explain|what is|what are|how (?:do|does|to)|tell me about|lesson on)\s+(.+)',
            lower
        )
        topic = topic_match.group(1).strip() if topic_match else lower
        # Try core teach engine first (more topics)
        try:
            from src.core.teach_engine import format_lesson as _cf, lookup as _cl
            lesson_result = _cf(topic)
            if "No lesson" not in lesson_result:
                return {"stdout": lesson_result, "status": "teach", "source": "teach_engine"}
        except Exception:
            pass
        if TEACH_ENGINE:
            return handle_teach_request(cmd)

    # ── Purple Team loop — Red + Blue + Remediation ───────────────────────
    _pt_triggers = PURPLE_TEAM_TRIGGERS if _LANG_LOADED else []
    if any(t in lower for t in _pt_triggers):
        return _query_brain_mode(cmd, "purple_team")

    # ── RAG knowledge base query ──────────────────────────────────────────
    _rag_triggers = RAG_TRIGGERS if _LANG_LOADED else []
    if any(t in lower for t in _rag_triggers):
        return _query_brain_mode(cmd, "rag_analyst")

    if lower.strip() in [b.lower() for b in _bare_tools] and TEACH_ENGINE:
        return handle_teach_request(lower.strip())

    # ── Tool execution ────────────────────────────────────────────────────
    parts  = cmd.strip().split()
    verb   = parts[0].lower() if parts else ""
    target = parts[1] if len(parts) > 1 else ""
    # Also try language layer resolve for natural phrases
    resolved_tool = (resolve_tool_alias(lower) if _LANG_LOADED else None) or _tool_map.get(verb)
    if resolved_tool and target:
        tool = resolved_tool
        # ── NARRATOR: announce before firing ──────────────────────────────
        narrate_tool(tool, target)
        if FRAMEWORK_LOADED:
            return run_tool_async(tool, target, {})
        cmds = {
            "nmap":         f"nmap -sV -sC --top-ports 1000 {target}",
            "nikto":        f"nikto -h {target}",
            "gobuster":     f"gobuster dir -u http://{target} -w /usr/share/wordlists/dirb/common.txt",
            "sqlmap":       f"sqlmap -u http://{target} --batch --dbs",
            "hydra":        f"hydra -l root -P /usr/share/wordlists/rockyou.txt {target} ssh",
            "subfinder":    f"subfinder -d {target}",
            "nuclei":       f"nuclei -u http://{target}",
            "amass":        f"amass enum -d {target}",
            "metasploit":   f"msfconsole -q -x 'search type:exploit target:{target}; exit'",
            "hashcat":      f"hashcat -m 0 -a 0 {target} /usr/share/wordlists/rockyou.txt",
            "wpscan":       f"wpscan --url http://{target} --enumerate p,u",
            "crackmapexec": f"crackmapexec smb {target}",
            "enum4linux":   f"enum4linux -a {target}",
            "ffuf":         f"ffuf -u http://{target}/FUZZ -w /usr/share/wordlists/dirb/common.txt",
        }
        return run_shell(cmds.get(tool, f"{tool} {target}"), timeout=120,
                         tool=tool, target=target)

    # ── System info ───────────────────────────────────────────────────────
    if any(x in lower for x in _status_triggers):
        return run_shell("uname -a && whoami && ip addr show 2>/dev/null | grep inet")

    # ── Report ────────────────────────────────────────────────────────────
    if any(x in lower for x in _report_triggers):
        if BLUE_TEAM_ENGINE:
            result = generate_report(hours=1, include_harden=True)
            fmt    = result.get("format", "html")
            path   = result.get("path", "")
            count  = result.get("finding_count", 0)
            return {
                "status": "success",
                "stdout": (
                    f"[ERR0RS] Security Audit Report generated\n"
                    f"  Format:   {fmt.upper()}\n"
                    f"  Findings: {count}\n"
                    f"  Path:     {path}\n"
                    f"  Note:     {result.get('note','')}\n\n"
                    f"Open in browser: {path}"
                ),
                "path":   path,
                "format": fmt,
            }
        result = run_shell(f"cd {ROOT_DIR} && python3 demo_report.py 2>&1", timeout=30)
        if result["returncode"] == 0:
            result["stdout"] = "Report generated → /tmp/errorz_report.html\n" + result["stdout"]
        return result

    # ── MCP / Ollama ──────────────────────────────────────────────────────
    if any(x in lower for x in _mcp_triggers):
        return run_shell("mcp-server --list-tools 2>/dev/null || echo 'mcp-kali-server not installed'")
    if any(x in lower for x in _ollama_triggers):
        return run_shell("ollama list 2>/dev/null || echo 'Ollama not running'")

    # ── Juice Shop CTF — forward to operator ─────────────────────────────
    import re as _re2
    if _re2.search(r"\bjuice[- ]?shop\b|\bsolve\s+juice", lower):
        try:
            from src.core.operator import get_operator
            result = get_operator().receive(cmd)
            return result
        except Exception as _je:
            return {"status": "error", "stdout": f"Juice Shop error: {_je}"}

    # ── Raw shell ─────────────────────────────────────────────────────────
    if cmd.startswith("$") or cmd.startswith("!"):
        return run_shell(cmd[1:].strip(), timeout=60)

    # ── RocketGod ─────────────────────────────────────────────────────────
    if any(t in lower for t in _rg_triggers):
        try:
            from src.tools.rocketgod import handle_rocketgod_request
            if any(x in lower for x in ["jammer","jam"]):
                r = handle_rocketgod_request({"action":"jammer_modes"})
                out = "\n".join([f"  [{k}] {v}" for k,v in r.get("modes",{}).items()])
                return {"stdout": f"[RocketGod] RF Jammer Modes:\n{out}", "status":"success"}
            elif any(x in lower for x in ["proto","rolling code","keyfob"]):
                r = handle_rocketgod_request({"action":"protopirate"})
                return {"stdout": f"ProtoPirate: {', '.join(r.get('protocols',[]))}", "status":"success"}
            elif "hackrf" in lower:
                r = handle_rocketgod_request({"action":"hackrf"})
                return {"stdout": f"HackRF: {r.get('description','')} @ {r.get('path','')}", "status":"success"}
            else:
                r = handle_rocketgod_request({"action":"search","prompt":cmd})
                results = r.get("results",[])
                out = "\n".join([f"  [{x['repo']}] {x['description']}" for x in results])
                return {"stdout": f"[RocketGod Search: {cmd}]\n{out or 'No results'}", "status":"success"}
        except Exception:
            pass

    # ── BadUSB ────────────────────────────────────────────────────────────
    if any(t in lower for t in _bu_triggers):
        try:
            from src.tools.badusb import nlp_to_flipper
            return nlp_to_flipper(cmd)
        except Exception:
            pass

    # ── Post-Exploitation Module ──────────────────────────────────────────
    _postex_triggers = [
        "postex", "post ex", "post-ex", "post exploitation", "post-exploitation",
        "situational awareness", "i have a shell", "got a shell", "after shell",
        "what do i do after", "maintain access", "cron job", "ssh key persist",
        "chisel tunnel", "socks proxy", "lazagne", "shell history", "env creds",
        "timestomp", "clear history", "clear logs", "covering tracks",
    ]
    if any(t in lower for t in _postex_triggers):
        try:
            from src.tools.postex.postex_module import PostExController
            ctrl   = PostExController()
            action = _extract_postex_action(lower)
            result = ctrl.run(action)
            out = f"[💀 POST-EX: {result.technique}]\n\n"
            out += f"Command : {result.command}\n\n"
            if result.output:
                out += f"{result.output}\n\n"
            if result.teach:
                out += f"[TEACH] {result.teach}\n\n"
            if result.defend:
                out += f"[DEFEND] {result.defend}"
            return {"stdout": out, "status": "success" if result.success else "info", "source": "postex"}
        except Exception as e:
            pass

    # ── Privilege Escalation Module ───────────────────────────────────────
    _privesc_triggers = [
        "privesc", "privilege escalation", "escalate", "get root", "get system",
        "become root", "linpeas", "winpeas", "suid", "sudo exploit",
        "token impersonation", "potato attack", "seimpersonate",
        "alwaysinstallelevated", "unquoted service", "docker group",
    ]
    if any(t in lower for t in _privesc_triggers):
        try:
            from src.tools.postex.privesc_module import PrivescController
            ctrl   = PrivescController()
            action = _extract_privesc_action(lower)
            result = ctrl.run(action)
            vuln_icon = "🔴" if result.vulnerable else "⚪"
            out = f"[⬆️  PRIVESC: {result.technique}]\n\n"
            out += f"Command    : {result.command}\n"
            out += f"Vulnerable : {vuln_icon} {result.vulnerable}\n\n"
            if result.output:
                out += f"{result.output[:800]}\n\n"
            if result.exploit_cmd and result.vulnerable:
                out += f"[EXPLOIT]  {result.exploit_cmd}\n\n"
            if result.teach:
                out += f"[TEACH]  {result.teach}\n\n"
            if result.defend:
                out += f"[DEFEND] {result.defend}"
            return {"stdout": out, "status": "success", "source": "privesc"}
        except Exception as e:
            pass

    # ── Lateral Movement Module ───────────────────────────────────────────
    _lateral_triggers = [
        "lateral movement", "lateral move", "pass the hash", "pth attack",
        "kerberoast", "dcsync", "bloodhound", "psexec", "wmiexec",
        "smb spray", "password spray", "spread through network", "move laterally",
    ]
    if any(t in lower for t in _lateral_triggers):
        try:
            from src.tools.postex.lateral_movement import LateralMovementController
            ctrl   = LateralMovementController()
            action = _extract_lateral_action(lower)
            result = ctrl.run(action, {"target": target or "192.168.1.0/24"})
            out = f"[🔀 LATERAL: {result.technique}]\n\n"
            out += f"Command : {result.command}\n\n"
            if result.teach:
                out += f"[TEACH]  {result.teach}\n\n"
            if result.defend:
                out += f"[DEFEND] {result.defend}"
            return {"stdout": out, "status": "success", "source": "lateral"}
        except Exception as e:
            pass

    # ── Wireless Module ───────────────────────────────────────────────────
    _wireless_triggers = [
        "wireless pentest", "wifi pentest", "evil twin", "pmkid attack",
        "deauth clients", "crack handshake", "monitor mode", "airodump",
        "wpa crack", "wpa2 crack", "rogue ap", "handshake capture",
    ]
    if any(t in lower for t in _wireless_triggers):
        try:
            from src.tools.wireless.wireless_module import WirelessModule
            w      = WirelessModule()
            action = _extract_wireless_action(lower)
            result = w.run(action, {"interface": "wlan0", "mon_interface": "wlan0mon"})
            out = f"[📡 WIRELESS: {result.technique}]\n\n"
            out += f"Command : {result.command}\n\n"
            if result.teach:
                out += f"[TEACH]  {result.teach}\n\n"
            if result.defend:
                out += f"[DEFEND] {result.defend}"
            return {"stdout": out, "status": "success", "source": "wireless"}
        except Exception as e:
            pass

    # ── Social Engineering Module ─────────────────────────────────────────
    _social_triggers = [
        "social engineering", "phishing email", "spear phish", "phishing template",
        "email campaign", "harvest emails", "vishing", "pretexting",
        "linkedin recon", "email harvest",
    ]
    if any(t in lower for t in _social_triggers):
        try:
            from src.tools.social.social_module import SocialEngineeringController
            ctrl   = SocialEngineeringController()
            action = _extract_social_action(lower)
            params = {}
            if target:
                if "." in target:
                    params["domain"] = target
                else:
                    params["company"] = target
            result = ctrl.run(action, params)
            out = f"[🎭 SOCIAL ENG: {result.technique}]\n\n{result.output}"
            if result.teach:
                out += f"\n\n[TEACH]  {result.teach}"
            if result.defend:
                out += f"\n\n[DEFEND] {result.defend}"
            return {"stdout": out, "status": "success", "source": "social"}
        except Exception as e:
            pass

    # ── Cloud Security Module ─────────────────────────────────────────────
    _cloud_triggers = [
        "cloud security", "aws enum", "aws iam", "aws s3", "azure enum",
        "azure rbac", "gcp enum", "gcp iam", "cloud audit", "cloud pentest",
        "validate aws keys", "aws keys", "leaked aws", "s3 bucket",
        "prowler scan", "cloud misconfiguration", "cloud credentials",
        "enumerate cloud", "cloud recon", "azure storage", "gcs bucket",
        "iam enum", "aws whoami", "gcp whoami", "azure whoami",
    ]
    if any(t in lower for t in _cloud_triggers):
        if CLOUD_ENGINE:
            action = _extract_cloud_action(lower)
            return {"stdout": run_cloud(action), "status": "success", "source": "cloud"}

    # ── CTF Solver Mode ───────────────────────────────────────────────────
    _ctf_triggers = [
        "ctf", "capture the flag", "ctf mode", "ctf solver",
        "ctf web", "ctf pwn", "ctf crypto", "ctf forensics", "ctf rev",
        "solve ctf", "help me with ctf", "ctf challenge",
    ]
    if any(t in lower for t in _ctf_triggers):
        if CTF_ENGINE:
            category = _extract_ctf_category(lower)
            return {"stdout": run_ctf(category), "status": "success", "source": "ctf"}

    # ── OPSEC Mode ────────────────────────────────────────────────────────
    _opsec_triggers = [
        "opsec", "operational security", "stay anonymous", "anonymity",
        "proxychains", "tor setup", "mac spoof", "vpn tor", "persona management",
        "sock puppet", "cover tracks", "anti forensics", "anti-forensics",
        "opsec checklist", "tradecraft", "avoid detection", "engagement hygiene",
    ]
    if any(t in lower for t in _opsec_triggers):
        if OPSEC_ENGINE:
            topic = _extract_opsec_topic(lower)
            return {"stdout": run_opsec(topic), "status": "success", "source": "opsec"}

    # ── Campaign Manager ──────────────────────────────────────────────────
    _campaign_triggers = [
        "campaign", "new campaign", "create campaign", "start engagement",
        "campaign status", "list campaigns", "add finding", "log finding",
        "add credential", "log credential", "register session",
        "close campaign", "engagement status",
    ]
    if any(t in lower for t in _campaign_triggers):
        if CAMPAIGN_ENGINE:
            return handle_campaign_command(cmd)

    # ── Auto Kill Chain ────────────────────────────────────────────────────
    _killchain_triggers = [
        "auto pentest", "full pentest", "automated pentest", "run kill chain",
        "full auto", "auto scan and exploit", "full engagement",
        "automated engagement", "dry run pentest", "supervised pentest",
    ]
    if any(t in lower for t in _killchain_triggers):
        if KILLCHAIN_ENGINE:
            tgt = target or parts[1] if len(parts) > 1 else ""
            mode = "DRY_RUN" if "dry" in lower else (
                   "FULL_AUTO" if "full auto" in lower else "SUPERVISED")
            return handle_killchain_command({"target": tgt, "mode": mode})

    # ── Professional Report ────────────────────────────────────────────────
    _pro_report_triggers = [
        "pro report", "professional report", "generate pro report",
        "full report", "pentest report", "engagement report",
        "client report", "generate report", "debrief",
    ]
    if any(t in lower for t in _pro_report_triggers):
        if PRO_REPORTER:
            return handle_report_command({})

    # ── Credential Engine ──────────────────────────────────────────────────
    _cred_triggers = [
        "crack all hashes", "crack hashes", "spray credentials",
        "credential spray", "password spray creds", "analyze passwords",
        "password patterns", "import hashes", "bulk import creds",
        "credential engine", "cred summary", "cred engine",
    ]
    if any(t in lower for t in _cred_triggers):
        if CRED_ENGINE:
            from src.tools.credentials.credential_engine import cred_engine as _ce
            if "crack" in lower:
                r = _ce.crack_all()
                return {"status": "success", "stdout": str(r), "source": "cred_engine"}
            if "spray" in lower:
                tgts = [target] if target else []
                r = _ce.spray(tgts)
                return {"status": "success", "stdout": str(r), "source": "cred_engine"}
            if "analyz" in lower or "pattern" in lower:
                return {"status": "success", "stdout": _ce.analyze_patterns(), "source": "cred_engine"}
            return {"status": "success", "stdout": _ce.summary(), "source": "cred_engine"}

    # ── Social Engineering Engine ──────────────────────────────────────────
    _se_engine_triggers = [
        "social engineering", "phishing campaign", "build phishing",
        "vishing script", "call script", "pretext recommend",
        "se curriculum", "se topics", "teach me social engineering",
        "se engine", "human variable", "osint recon target",
        "spear phish template", "phishing template", "gophish setup",
    ]
    if any(t in lower for t in _se_engine_triggers):
        if SE_ENGINE:
            return handle_se_command(cmd)

    # ── AI Threat Intelligence Engine ─────────────────────────────────────
    _ai_threat_cmd_triggers = [
        "wormgpt", "fraudgpt", "criminal ai tools", "ai threat landscape",
        "corporate briefing", "board briefing", "executive briefing",
        "deepfake fraud", "voice clone attack", "ai malware",
        "mitre atlas", "ai attack framework", "prompt injection threat",
        "what are attackers using", "current threat landscape",
        "brief the board", "fortune 500 brief", "ai threat intel",
    ]
    if any(t in lower for t in _ai_threat_cmd_triggers):
        if AI_THREAT_ENGINE:
            return handle_ai_threat_command(cmd)

    # ── Teach engine second pass ──────────────────────────────────────────
    if TEACH_ENGINE:
        lesson = find_lesson(cmd)
        if lesson:
            from src.education.teach_engine import format_lesson
            return {"stdout": format_lesson(lesson), "status":"success", "source":"errz_builtin"}

    # ── ERR0RS Native Brain fallback (replaces Ollama direct + mr7) ─────────
    return _query_brain(cmd)


def _extract_postex_action(lower: str) -> str:
    """Map natural language to a PostExController action key."""
    mapping = {
        ("lazagne", "credential harvest", "cred harvest"):                "lazagne",
        ("shadow", "/etc/shadow"):                                        "shadow",
        ("shell history", "bash history", "history files"):               "history",
        ("env cred", "environment variable", "env var"):                  "env_creds",
        ("process arg", "proc cred"):                                     "proc_creds",
        ("network map", "arp table", "network info", "ip addr"):          "network",
        ("domain enum", "active directory", "domain admin"):              "domain",
        ("sensitive file", "hunt file", "find credential file"):         "sensitive_files",
        ("sysinfo", "system info", "os version"):                         "sysinfo",
        ("cron", "crontab"):                                              "cron",
        ("ssh key", "authorized key"):                                    "ssh_key",
        ("systemd", "service persist"):                                   "systemd",
        ("cleanup", "remove artifact"):                                   "cleanup",
        ("socks", "socks5", "dynamic proxy"):                             "socks",
        ("ssh forward", "port forward", "local forward"):                 "ssh_forward",
        ("chisel server", "chisel attacker"):                             "chisel_server",
        ("chisel client", "chisel target"):                               "chisel_client",
        ("portfwd", "meterpreter pivot"):                                 "portfwd",
        ("clear history", "bash history clear"):                          "clear_history",
        ("clear auth", "auth log", "clear log"):                          "clear_auth",
        ("timestomp",):                                                   "timestomp",
        ("full report", "situational awareness", "full awareness"):       "full_report",
        ("pivot", "pivoting"):                                            "socks",
        ("persist", "maintain access"):                                   "cron",
        ("whoami", "who am i", "current user"):                           "whoami",
    }
    for keywords, action in mapping.items():
        if any(k in lower for k in keywords):
            return action
    return "full_report"


def _extract_privesc_action(lower: str) -> str:
    """Map natural language to a PrivescController action key."""
    if any(k in lower for k in ("linpeas",)):           return "linpeas"
    if any(k in lower for k in ("winpeas",)):           return "winpeas"
    if any(k in lower for k in ("suid", "gtfobins")):   return "suid"
    if any(k in lower for k in ("sudo",)):              return "sudo"
    if any(k in lower for k in ("passwd", "/etc/pass")): return "etc_passwd"
    if any(k in lower for k in ("capabilit", "getcap")): return "caps"
    if any(k in lower for k in ("docker",)):            return "docker"
    if any(k in lower for k in ("alwaysinstall", "msi")): return "aie"
    if any(k in lower for k in ("unquoted",)):          return "unquoted"
    if any(k in lower for k in ("potato", "seimpersonat", "impersonat")): return "seimpersonate"
    return "all"


def _extract_lateral_action(lower: str) -> str:
    """Map natural language to a LateralMovementController action key."""
    if any(k in lower for k in ("pass the hash", "pth")):          return "pth"
    if any(k in lower for k in ("psexec",)):                        return "psexec"
    if any(k in lower for k in ("wmiexec", "wmi exec")):            return "wmiexec"
    if any(k in lower for k in ("kerberoast",)):                    return "kerberoast"
    if any(k in lower for k in ("dcsync", "dc sync")):              return "dcsync"
    if any(k in lower for k in ("bloodhound",)):                    return "bloodhound"
    return "smb_spray"


def _extract_wireless_action(lower: str) -> str:
    """Map natural language to a WirelessModule action key."""
    if any(k in lower for k in ("monitor mode", "enable monitor")):   return "monitor_on"
    if any(k in lower for k in ("scan", "airodump", "discover")):      return "scan"
    if any(k in lower for k in ("capture", "targeted")):               return "capture"
    if any(k in lower for k in ("deauth", "disconnect")):              return "deauth"
    if any(k in lower for k in ("crack", "wpa crack", "handshake crack")): return "crack"
    if any(k in lower for k in ("pmkid",)):                            return "pmkid"
    if any(k in lower for k in ("evil twin", "rogue ap", "fake ap")):  return "evil_twin"
    return "scan"


def _extract_social_action(lower: str) -> str:
    """Map natural language to a SocialEngineeringController action key."""
    if any(k in lower for k in ("harvest email", "find email")):       return "harvest_emails"
    if any(k in lower for k in ("linkedin",)):                         return "linkedin_recon"
    if any(k in lower for k in ("list template", "show template")):    return "list_templates"
    if any(k in lower for k in ("spear phish", "targeted phish")):     return "spear_phish"
    if any(k in lower for k in ("vishing", "voice phish", "helpdesk call")): return "vishing_helpdesk"
    if any(k in lower for k in ("password reset", "reset vishing")):   return "vishing_reset"
    return "phish_template"


def _extract_cloud_action(lower: str) -> str:
    """Map natural language to a cloud_module action key."""
    if any(k in lower for k in ("aws whoami", "aws identity", "caller identity")): return "aws_whoami"
    if any(k in lower for k in ("aws iam", "iam enum", "list users", "list roles")): return "aws_iam"
    if any(k in lower for k in ("s3", "s3 bucket", "bucket audit")):               return "aws_s3"
    if any(k in lower for k in ("prowler",)):                                       return "aws_prowler"
    if any(k in lower for k in ("azure whoami", "azure identity")):                 return "azure_whoami"
    if any(k in lower for k in ("azure rbac", "role assignment")):                  return "azure_rbac"
    if any(k in lower for k in ("azure storage", "blob storage")):                  return "azure_storage"
    if any(k in lower for k in ("gcp whoami", "gcp identity")):                     return "gcp_whoami"
    if any(k in lower for k in ("gcp iam",)):                                       return "gcp_iam"
    if any(k in lower for k in ("gcs bucket", "gcp storage")):                      return "gcp_storage"
    return ""  # show full menu


def _extract_ctf_category(lower: str) -> str:
    """Map natural language to a CTF category."""
    if any(k in lower for k in ("web", "sqli", "xss", "ssti", "lfi", "jwt")):         return "web"
    if any(k in lower for k in ("pwn", "binary", "bof", "buffer overflow", "rop")):   return "pwn"
    if any(k in lower for k in ("crypto", "cryptography", "rsa", "xor", "hash")):     return "crypto"
    if any(k in lower for k in ("forensics", "forensic", "steg", "pcap", "memory")):  return "forensics"
    if any(k in lower for k in ("rev", "reversing", "reverse engineering", "ghidra")): return "rev"
    return ""  # show full menu


def _extract_opsec_topic(lower: str) -> str:
    """Map natural language to an OPSEC topic."""
    if any(k in lower for k in ("tor", "proxychains")):                                 return "tor"
    if any(k in lower for k in ("mac spoof", "mac address")):                           return "mac"
    if any(k in lower for k in ("vpn", "whonix", "mullvad")):                           return "vpn"
    if any(k in lower for k in ("persona", "sock puppet", "fake identity")):             return "persona"
    if any(k in lower for k in ("anti forensics", "anti-forensics", "timestomp",
                                 "cover tracks", "log wipe", "clear log")):              return "antiforensics"
    if any(k in lower for k in ("checklist", "pre engagement", "post engagement")):      return "checklist"
    return ""  # show full menu


def _query_brain(prompt: str) -> dict:
    """Route through ERR0RS Native Brain — auto-selects the best mode."""
    if BRAIN_ENGINE:
        result = handle_brain_request({"action": "ask", "prompt": prompt, "mode": "auto"})
        mode_name = result.get("mode_name", "ERR0RS Brain")
        icon = result.get("icon", "🧠")
        return {
            "status": result.get("status", "error"),
            "stdout": f"[{icon} {mode_name}]\n\n{result.get('stdout', result.get('error', 'No response'))}",
            "source": "errz_brain_local",
        }
    return query_ollama(prompt)


def _query_brain_mode(prompt: str, mode: str) -> dict:
    """Route through ERR0RS Native Brain with a specific forced mode."""
    if BRAIN_ENGINE:
        result = handle_brain_request({"action": "ask", "prompt": prompt, "mode": mode})
        mode_name = result.get("mode_name", mode)
        icon = result.get("icon", "🧠")
        return {
            "status": result.get("status", "error"),
            "stdout": f"[{icon} {mode_name}]\n\n{result.get('stdout', result.get('error', 'No response'))}",
            "source": "errz_brain_local",
            "mode": mode,
        }
    return query_ollama(prompt)


# ═══════════════════════════════════════════════════════════════════════════
# WEBSOCKET SERVER — live terminal streaming
# ═══════════════════════════════════════════════════════════════════════════

# ─────────────────────────────────────────────────────────────────────────────
# Demo-mode helpers (v3.8 Phase 1)
#
# These drive the step-at-a-time teach demo flow over the WebSocket
# protocol. The dispatch in ws_terminal_handler creates a DemoState
# when a recipe-backed teach intent arrives and all gates pass; these
# helpers do the actual message-sending and state advancement.
#
# DESIGN: all step EXECUTION happens through the existing tool-running
# infrastructure (subprocess + safety gate). These helpers only manage
# the conversation around it — intent, command-display, post-output
# narration. Separation of concerns: demo flow vs. tool execution.
# ─────────────────────────────────────────────────────────────────────────────

# Re-import DemoState here so it's visible to the launcher module.
# Lazy-imported at first demo dispatch to avoid bootstrap cost when
# the launcher starts but no demo ever runs.
DemoState = None  # type: ignore  — populated on first demo


def _ensure_demo_imports():
    """Import DemoState into the launcher's namespace lazily."""
    global DemoState
    if DemoState is None:
        from src.teach.demo_runner import DemoState as _DS
        DemoState = _DS


async def _send_demo_intro(websocket, plan):
    """Send the opening message of a demo: description, step count,
    and a 'continue / stop' prompt. After this, the demo is in
    awaiting_input=True awaiting_kind='start' state."""
    intro = (
        f"\n[ERR0RS] 🎓 Demo: {plan.display_name}\n"
        f"{plan.description}\n\n"
        f"This demo has {len(plan.steps)} steps. All commands target "
        f"{plan.default_target} only — nothing leaves this machine.\n\n"
        f"Type 'continue' to start step 1, or 'stop' to cancel.\n"
    )
    await websocket.send(json.dumps({"type": "system", "data": intro}))


async def _send_demo_step_preview(websocket, plan, state):
    """Show the next step's intent + command, then pause for user
    confirmation. State stays awaiting_input=True awaiting_kind='step'."""
    step = state.current()
    if step is None:
        return
    n = state.current_step + 1
    total = len(plan.steps)
    body = (
        f"\n[ERR0RS] 📚 Step {n}/{total}: {step.name}\n"
        f"{step.intent}\n\n"
        f"  $ {step.command}\n\n"
        f"Type 'continue' to run this step, 'skip' to skip to next, "
        f"or 'stop' to end the demo.\n"
    )
    await websocket.send(json.dumps({"type": "system", "data": body}))


async def _send_demo_complete(websocket, plan):
    """Send the closing message of a demo with next_steps suggestions."""
    next_block = "\n".join(f"  • {s}" for s in plan.next_steps) if plan.next_steps else "  (no further suggestions)"
    msg = (
        f"\n[ERR0RS] 🏁 Demo complete: {plan.display_name}\n\n"
        f"Where to go from here:\n{next_block}\n"
    )
    await websocket.send(json.dumps({"type": "system", "data": msg}))


async def _run_demo_step(websocket, session_id, state):
    """Execute the current demo step's command. Streams output back to
    the WS via the same pattern as a normal `run` — but the command is
    from the recipe, not the user.

    After the command completes, this also asks gemma3:1b (via CONV_ENGINE)
    to narrate what just happened, using the recipe's teach_chunks hint
    if present. Then advances state to the next step (or completion).
    """
    step = state.current()
    if step is None:
        return

    gate = check_command(step.command)
    if not gate.allowed:
        _active_demos.pop(session_id, None)
        await websocket.send(json.dumps({"type": "error", "data": gate.reason}))
        await websocket.send(json.dumps({"type": "done",
            "data": "[ERR0RS] Demo stopped by the safety gate."}))
        return

    # Send the "running" marker so the UI knows the command is live
    await websocket.send(json.dumps({
        "type": "system",
        "data": f"[ERR0RS] ▶ Running: {step.command}\n"
    }))

    # Capture output as we stream so we can hand it to gemma for narration
    captured_stdout = []
    captured_stderr = []
    rc = -1

    try:
        import subprocess as _subp
        import asyncio as _aio
        # Use shell=True so pipe chains in the recipe (head | awk) work
        proc = _subp.Popen(
            step.command,
            shell=True,
            stdout=_subp.PIPE,
            stderr=_subp.PIPE,
            text=True,
            bufsize=1,
        )

        async def _pump_stream(stream, kind, capture):
            """Read lines from subprocess pipe and emit each to WS."""
            loop = _aio.get_event_loop()
            while True:
                line = await loop.run_in_executor(None, stream.readline)
                if not line:
                    break
                capture.append(line)
                await websocket.send(json.dumps({
                    "type": "stdout" if kind == "stdout" else "stderr",
                    "data": line,
                }))

        # Pump stdout and stderr concurrently. Bounded by step.timeout.
        try:
            await _aio.wait_for(
                _aio.gather(
                    _pump_stream(proc.stdout, "stdout", captured_stdout),
                    _pump_stream(proc.stderr, "stderr", captured_stderr),
                ),
                timeout=step.timeout,
            )
        except _aio.TimeoutError:
            proc.terminate()
            await websocket.send(json.dumps({
                "type": "system",
                "data": f"[ERR0RS] ⏱  Step timed out after {step.timeout}s — moving on\n"
            }))

        rc = proc.wait(timeout=2) if proc.poll() is not None else 0
    except Exception as e:
        await websocket.send(json.dumps({
            "type": "system",
            "data": f"[ERR0RS] ⚠ Step failed: {type(e).__name__}: {e}\n"
        }))

    # Inline explanation: if the recipe provides one, use it directly.
    # Otherwise hand the output to gemma3:1b via CONV_ENGINE for narration.
    output_summary = "".join(captured_stdout[-30:])  # last 30 lines max
    if step.explain_after:
        await websocket.send(json.dumps({
            "type": "system",
            "data": f"\n[ERR0RS] 💡 {step.explain_after}\n"
        }))
    elif CONV_ENGINE and output_summary.strip():
        # Ask gemma to narrate. Run in background thread so we don't
        # block the WS loop while gemma generates.
        await websocket.send(json.dumps({
            "type": "system",
            "data": "\n[ERR0RS] 🧠 Explaining the output...\n"
        }))
        narrate_query = (
            f"A student just ran this command as part of a teach demo "
            f"about {state.plan.display_name}:\n\n"
            f"  $ {step.command}\n\n"
            f"The output was:\n\n{output_summary}\n\n"
            f"Briefly explain what they're looking at — what's interesting, "
            f"what's expected, what they should pay attention to. Keep it "
            f"under 200 words. Don't repeat the command back to them."
        )
        import asyncio as _aio_narr
        narr_buf = []

        def _narr_on_token(token):
            narr_buf.append(token)
            combined = "".join(narr_buf)
            if len(combined) >= 60 or "\n" in combined:
                try:
                    _aio_narr.run_coroutine_threadsafe(
                        websocket.send(json.dumps({
                            "type": "chat_token", "data": combined
                        })),
                        _WS_LOOP
                    ).result(timeout=5)
                except Exception:
                    pass
                narr_buf.clear()

        def _narr_on_done(_full):
            if narr_buf:
                try:
                    _aio_narr.run_coroutine_threadsafe(
                        websocket.send(json.dumps({
                            "type": "chat_token", "data": "".join(narr_buf)
                        })),
                        _WS_LOOP
                    ).result(timeout=5)
                except Exception:
                    pass
                narr_buf.clear()
            try:
                _aio_narr.run_coroutine_threadsafe(
                    websocket.send(json.dumps({"type": "chat_done", "data": ""})),
                    _WS_LOOP
                ).result(timeout=5)
            except Exception:
                pass

        import threading as _t_narr
        _t_narr.Thread(
            target=CONV_ENGINE.chat_stream,
            kwargs={
                "user_msg":   narrate_query,
                "session_id": f"{session_id}_demo_narrate",
                "on_token":   _narr_on_token,
                "on_done":    _narr_on_done,
            },
            daemon=True,
        ).start()

    # Advance to next step
    state.advance()
    if state.is_done():
        state.awaiting_input = False
        await _send_demo_complete(websocket, state.plan)
        _active_demos.pop(session_id, None)
    else:
        state.awaiting_input = True
        state.awaiting_kind = "step"
        await _send_demo_step_preview(websocket, state.plan, state)


async def _handle_demo_continuation(websocket, session_id, state, command):
    """Route continue/skip/stop messages into the active demo state.
    Called from the WS dispatch when _peek_cmd matched a magic word
    and the session has an active awaiting_input demo."""
    if command in ("stop", "quit", "exit"):
        _active_demos.pop(session_id, None)
        await websocket.send(json.dumps({
            "type": "system",
            "data": f"[ERR0RS] Demo cancelled.\n"
        }))
        return

    if command == "skip":
        # Skip the current step entirely
        state.advance()
        if state.is_done():
            state.awaiting_input = False
            await _send_demo_complete(websocket, state.plan)
            _active_demos.pop(session_id, None)
        else:
            state.awaiting_input = True
            state.awaiting_kind = "step"
            await _send_demo_step_preview(websocket, state.plan, state)
        return

    # 'continue' or 'next'
    state.awaiting_input = False
    if state.awaiting_kind == "start":
        # Show step 1 preview (don't run it yet — give the user one more
        # chance to back out after seeing the actual command)
        state.awaiting_input = True
        state.awaiting_kind = "step"
        await _send_demo_step_preview(websocket, state.plan, state)
    elif state.awaiting_kind == "step":
        await _run_demo_step(websocket, session_id, state)


async def ws_terminal_handler(websocket):
    global _active_agent, _active_recon, _threat_detector
    """
    WebSocket handler for live terminal sessions.

    Protocol (JSON messages):
      CLIENT → SERVER:
        {"type": "run",    "command": "nmap 192.168.1.1", "teach": true}
        {"type": "stdin",  "data": "yes\n"}
        {"type": "key",    "data": "\x03"}   ← Ctrl+C
        {"type": "kill"}

      SERVER → CLIENT:
        {"type": "system",     "data": "[ERR0RS] Spawned: nmap ..."}
        {"type": "output",     "data": "PORT   STATE  SERVICE"}
        {"type": "teach",      "data": "[ERR0RS] Port 22 = SSH ..."}
        {"type": "teach_block","data": "=====\n[ERR0RS TEACHES]..."}
        {"type": "error",      "data": "PTY fork failed"}
        {"type": "done",       "data": "[ERR0RS] Process complete."}
    """
    # Browsers do NOT apply CORS to WebSockets, so check the caller ourselves
    # before anything else. This socket runs commands.
    _req     = getattr(websocket, "request", None)          # websockets >= 14
    _headers = _req.headers if _req is not None else websocket.request_headers
    _refused = refusal_reason(websocket.remote_address[0], _headers.get("Host"),
                              _headers.get("Origin"), HTTP_PORT)
    if _refused:
        log.warning("[security] refused WebSocket: %s", _refused)
        await websocket.close(1008, "Forbidden")
        return

    session_id = id(websocket)
    _ws_clients[session_id] = websocket
    proc = None

    # ── Register this WS client with the narrator ─────────────────────────
    # Pass the running event loop explicitly so the narrator can schedule
    # async sends from any worker thread (Bug 1 fix, 2026-05-23).
    if NARRATOR and narrator:
        try:
            import asyncio as _asyncio_reg
            _ws_loop = _asyncio_reg.get_event_loop()
        except Exception:
            _ws_loop = None
        narrator.register_ws(websocket.send, loop=_ws_loop)

    try:
        await websocket.send(json.dumps({
            "type": "system",
            "data": f"[ERR0RS] WebSocket connected. Session {session_id}\n"
                    "[ERR0RS] Type commands below. Add '--teach' for inline education.\n"
                    "[ERR0RS] Use $ prefix for raw shell. Ctrl+C to stop running tools.\n"
                    "[ERR0RS] 📡 Live Narrator active — all actions explained in real time."
        }))

        # Auto-start demo if --demo flag was passed
        if DEMO_MODE and DEMO_AVAILABLE:
            import asyncio as _asyncio_demo
            _demo_loop = _asyncio_demo.get_event_loop()
            await websocket.send(json.dumps({"type": "system",
                "data": "[ERR0RS] 🎬 DEMO MODE — Starting demonstration in 2 seconds..."}))
            def _demo_broadcast(evt):
                try:
                    if not websocket.closed:
                        _asyncio_demo.run_coroutine_threadsafe(
                            websocket.send(json.dumps(evt)), _demo_loop
                        )
                except Exception:
                    pass
            _start_demo(broadcast_fn=_demo_broadcast, speed=1.2)

        async for message in websocket:
            try:
                msg = json.loads(message)
            except Exception:
                continue

            mtype = msg.get("type", "run")

            # ── Stdin forwarding to running process ───────────────────────
            if mtype == "stdin":
                if proc and proc.is_running:
                    proc.send_input(msg.get("data", ""))
                continue

            # ── Raw key (Ctrl+C etc) ──────────────────────────────────────
            if mtype == "key":
                if proc and proc.is_running:
                    data = msg.get("data", "")
                    proc.send_raw(data.encode("utf-8", errors="replace"))
                continue

            # ── Kill current process ──────────────────────────────────────
            if mtype == "kill":
                if proc and proc.is_running:
                    proc.terminate()
                    await websocket.send(json.dumps({"type":"system","data":"[ERR0RS] Process killed."}))
                continue

            # ── Active demo continuation hook ─────────────────────────────
            # If this session has an active demo waiting for user input,
            # intercept "continue" / "skip" / "stop" before the normal
            # command parser sees them. This is what makes the
            # step-at-a-time demo flow work in the WS protocol.
            if mtype == "run":
                _peek_cmd = (msg.get("command") or "").strip().lower()
                _demo_state = _active_demos.get(session_id)
                if _demo_state and _demo_state.awaiting_input and _peek_cmd in ("continue", "next", "skip", "stop", "quit", "exit"):
                    await _handle_demo_continuation(
                        websocket, session_id, _demo_state, _peek_cmd
                    )
                    continue

            # ── Run a command ─────────────────────────────────────────────
            if mtype == "run":
                raw_cmd   = msg.get("command", "").strip()
                teach_flag = msg.get("teach", False) or "--teach" in raw_cmd or "-t" in raw_cmd.split()

                # Clean --teach flag from command
                clean_cmd = raw_cmd.replace("--teach", "").replace(" -t ", " ").strip()

                # Kill any existing process
                if proc and proc.is_running:
                    proc.terminate()

                # Parse intent
                if LIVE_TERMINAL:
                    intent = parse_intent(clean_cmd)
                else:
                    intent = {"tool": None, "target": None, "raw_cmd": clean_cmd,
                              "execute": True, "teach": teach_flag, "mode": "execute"}

                # Teach intent dispatch
                # Bug 2 fix (2026-05-23, revised): parse_intent emits two
                # different shapes for teach-style requests:
                #   - 'teach nmap'         → mode='both',  execute=True, tool='nmap'
                #   - 'teach kerberoasting'→ mode='teach', execute=False, tool=None
                #   - 'teach me about X'   → mode='teach', execute=False, tool=None
                #   - 'nmap --teach'       → mode='both',  execute=True, tool='nmap', teach=True
                # The unifying signal is intent['teach'] is True AND there is
                # no target to actually run against. When that's the case
                # AND CONV_ENGINE is loaded, route through the conversation
                # engine for chunked-RAG enriched streaming output.
                _is_teach_intent = bool(intent.get("teach")) and not intent.get("target")

                # ─────────────────────────────────────────────────────────────
                # Demo mode dispatch — checks BEFORE the conversational path:
                #   1. Is this a teach intent?
                #   2. Does a recipe exist for this tool?
                #   3. Does the user's tier permit demo mode (LEARN+)?
                #   4. Is lab mode active (required by recipes for safety)?
                # If all gates pass, start the interactive step-by-step demo.
                # Otherwise fall through to the chunked-RAG conversational
                # path below (which always works regardless of tier).
                # ─────────────────────────────────────────────────────────────
                if _is_teach_intent:
                    # Extract topic for recipe lookup
                    _topic_raw = (intent.get("teach_topic")
                                  or intent.get("tool")
                                  or clean_cmd or "")
                    # Strip teach verbs for the topic
                    import re as _re_topic
                    _topic_match = _re_topic.match(
                        r'^\s*(?:teach(?:\s+me)?(?:\s+about)?|explain|what(?:\'s|\s+is)|tell\s+me\s+about)\s+(.+)$',
                        _topic_raw if isinstance(_topic_raw, str) else "",
                        _re_topic.IGNORECASE
                    )
                    _demo_topic = (_topic_match.group(1).strip() if _topic_match
                                   else _topic_raw).lower().strip()

                    # Try to build a demo plan
                    _demo_plan = None
                    try:
                        from src.teach.demo_runner import build_demo_plan
                        from src.security.operator_tier import current_tier, OperatorTier
                        _demo_plan = build_demo_plan(_demo_topic)
                    except Exception as _demo_err:
                        log.debug(f"demo_runner unavailable: {_demo_err}")

                    if _demo_plan is not None:
                        # We have a recipe — check tier and lab mode gates
                        _user_tier = current_tier()
                        _required = {
                            "EXPLORE": OperatorTier.EXPLORE,
                            "LEARN":   OperatorTier.LEARN,
                            "OPERATE": OperatorTier.OPERATE,
                        }.get(_demo_plan.min_tier, OperatorTier.LEARN)
                        _lab_on = os.environ.get("ERR0RS_LAB_MODE", "0") in ("1","true","yes","on")

                        if _user_tier < _required:
                            await websocket.send(json.dumps({
                                "type": "system",
                                "data": (
                                    f"[ERR0RS] Demo mode for '{_demo_plan.display_name}' "
                                    f"requires tier {_demo_plan.min_tier} or higher. "
                                    f"You're at {_user_tier.label()}. Set "
                                    f"ERR0RS_OPERATOR_TIER={_demo_plan.min_tier.lower()} "
                                    f"in your .env to enable it. Falling back to "
                                    f"conversational teach now..."
                                )
                            }))
                            # Fall through to CONV_ENGINE path below
                        elif _demo_plan.requires_lab_mode and not _lab_on:
                            await websocket.send(json.dumps({
                                "type": "system",
                                "data": (
                                    f"[ERR0RS] Demo mode for '{_demo_plan.display_name}' "
                                    f"requires lab mode. Add ERR0RS_LAB_MODE=1 to your "
                                    f".env and restart ERR0RS to enable it. Falling back "
                                    f"to conversational teach now..."
                                )
                            }))
                            # Fall through to CONV_ENGINE path below
                        else:
                            # All gates passed — start the demo
                            _ensure_demo_imports()
                            _active_demos[session_id] = DemoState(
                                plan=_demo_plan,
                                current_step=0,
                                awaiting_input=True,
                                awaiting_kind="start",
                            )
                            await _send_demo_intro(websocket, _demo_plan)
                            continue   # done; user's next "continue" will advance

                if _is_teach_intent and CONV_ENGINE:
                    # Extract the topic — prefer teach_topic, fall back to tool
                    # name, fall back to the raw command if nothing parsed out.
                    topic = (intent.get("teach_topic")
                             or intent.get("tool")
                             or clean_cmd)
                    # Strip leading teach-verbs for a cleaner reformulation
                    import re as _re_teach
                    _lead = _re_teach.match(
                        r'^\s*(?:teach(?:\s+me)?(?:\s+about)?|explain|what(?:\'s|\s+is)|tell\s+me\s+about)\s+(.+)$',
                        topic if isinstance(topic, str) else clean_cmd,
                        _re_teach.IGNORECASE
                    )
                    if _lead:
                        topic = _lead.group(1).strip()
                    teach_query = (
                        f"Teach me about {topic}. Cover what it is, how it works, "
                        f"typical use, what to look for in the output, key opsec "
                        f"considerations, and what to do next."
                    )

                    conv_model = CONV_ENGINE.model if CONV_ENGINE else "llm"
                    await websocket.send(json.dumps({
                        "type": "system",
                        "data": f"[ERR0RS] 🧠 {conv_model} — preparing teach answer (first response ~10s while model loads)..."
                    }))
                    op_state = None
                    try:
                        from src.core.operator import get_operator
                        op_state = get_operator().state
                    except Exception:
                        pass

                    import asyncio as _asyncio_teach
                    buffer_teach = []

                    def _teach_on_token(token):
                        buffer_teach.append(token)
                        combined = "".join(buffer_teach)
                        if len(combined) >= 60 or "\n" in combined:
                            try:
                                _asyncio_teach.run_coroutine_threadsafe(
                                    websocket.send(json.dumps({
                                        "type": "chat_token",
                                        "data": combined
                                    })),
                                    _WS_LOOP
                                ).result(timeout=5)
                            except Exception:
                                pass
                            buffer_teach.clear()

                    def _teach_on_done(full_reply):
                        if buffer_teach:
                            remaining = "".join(buffer_teach)
                            try:
                                _asyncio_teach.run_coroutine_threadsafe(
                                    websocket.send(json.dumps({
                                        "type": "chat_token",
                                        "data": remaining
                                    })),
                                    _WS_LOOP
                                ).result(timeout=5)
                            except Exception:
                                pass
                            buffer_teach.clear()
                        try:
                            _asyncio_teach.run_coroutine_threadsafe(
                                websocket.send(json.dumps({
                                    "type": "chat_done",
                                    "data": ""
                                })),
                                _WS_LOOP
                            ).result(timeout=5)
                        except Exception:
                            pass

                    import threading as _threading_teach
                    _teach_thread = _threading_teach.Thread(
                        target=CONV_ENGINE.chat_stream,
                        kwargs={
                            "user_msg":       teach_query,
                            "session_id":     str(session_id),
                            "operator_state": op_state,
                            "on_token":       _teach_on_token,
                            "on_done":        _teach_on_done,
                        },
                        daemon=True
                    )
                    _teach_thread.start()
                    continue

                # Legacy teach-only mode (CONV_ENGINE unavailable, e.g. Ollama down)
                if intent["mode"] == "teach" and not intent["execute"]:
                    if TEACH_ENGINE:
                        result = handle_teach_request(clean_cmd)
                        await websocket.send(json.dumps({
                            "type": "teach_block",
                            "data": result["stdout"]
                        }))
                    continue

                # Build actual command
                if intent.get("raw_cmd"):
                    final_cmd = intent["raw_cmd"]
                    tool      = ""
                elif intent["tool"] and intent["target"] and LIVE_TERMINAL:
                    final_cmd = build_command(intent["tool"], intent["target"])
                    tool      = intent["tool"]
                elif intent["tool"] and LIVE_TERMINAL:
                    # Tool with no target — teach instead
                    if TEACH_ENGINE:
                        result = handle_teach_request(intent["tool"])
                        await websocket.send(json.dumps({"type":"teach_block","data":result["stdout"]}))
                        await websocket.send(json.dumps({"type":"system",
                            "data":"[ERR0RS] Provide a target to run this tool. Example: nmap 192.168.1.1"}))
                    continue
                else:
                    # Not a tool command — route through normal handler
                    # ── Recon Engine ─────────────────────────────────────
                    _recon_re = __import__('re').compile(
                        r'^(?:recon|scan)\s+(?P<target>\S+)(?:\s+(?P<depth>passive|active|web|full))?',
                        __import__('re').IGNORECASE
                    )
                    _recon_stop = __import__('re').compile(r'^(?:stop recon|recon stop)', __import__('re').IGNORECASE)

                    if _recon_stop.match(clean_cmd):
                        if _active_recon:
                            _active_recon.stop()
                            _active_recon = None
                            await websocket.send(json.dumps({"type":"system","data":"[RECON] Stopped."}))
                        else:
                            await websocket.send(json.dumps({"type":"system","data":"[RECON] No recon running."}))
                        continue

                    _recon_match = _recon_re.match(clean_cmd) if RECON_ENGINE_AVAILABLE else None
                    if _recon_match and not clean_cmd.lower().startswith(('scan ', 'nmap')):
                        # 'recon' command → recon engine; 'scan' alone falls through to tool executor
                        import asyncio as _asyncio_recon
                        _recon_loop = _asyncio_recon.get_event_loop()
                        def _recon_broadcast(evt):
                            try:
                                _asyncio_recon.run_coroutine_threadsafe(
                                    websocket.send(json.dumps(evt)), _recon_loop
                                )
                            except Exception as _bcast_err:
                                log.debug(f"recon broadcast failed: {_bcast_err}")
                        _active_recon = ReconEngine(broadcast_fn=_recon_broadcast)
                        _active_recon.start(
                            target=_recon_match.group("target"),
                            depth=_recon_match.group("depth") or "full",
                        )
                        continue

                    # ── Threat Detection ──────────────────────────────────────
                    elif clean_cmd.lower() in ("threat monitor", "monitor threats", "start threat detection", "threats"):
                        if THREAT_DETECTION_AVAILABLE:
                            import asyncio as _asyncio_td
                            _td_loop = _asyncio_td.get_event_loop()
                            def _td_broadcast(evt):
                                try:
                                    _asyncio_td.run_coroutine_threadsafe(
                                        websocket.send(json.dumps(evt)), _td_loop
                                    )
                                except Exception as _bcast_err:
                                    log.debug(f"threat broadcast failed: {_bcast_err}")
                            _threat_detector = ThreatDetector(broadcast_fn=_td_broadcast, poll_interval=30)
                            _threat_detector.start()
                        else:
                            await websocket.send(json.dumps({"type":"system","data":"[THREAT] Detection unavailable"}))
                        continue

                    elif clean_cmd.lower() in ("stop threats", "stop threat monitor", "threat stop"):
                        if _threat_detector:
                            _threat_detector.stop()
                            _threat_detector = None
                        continue

                    elif clean_cmd.lower() == "threat scan":
                        if THREAT_DETECTION_AVAILABLE and _threat_detector:
                            alerts = _threat_detector.scan_once()
                            await websocket.send(json.dumps({"type":"system",
                                "data":f"[THREAT] Scan complete — {len(alerts)} alerts"}))
                        else:
                            await websocket.send(json.dumps({"type":"system",
                                "data":"[THREAT] Start monitoring first: 'threat monitor'"}))
                        continue

                    # ── Manual / Help ────────────────────────────────────────
                    elif clean_cmd.lower() in ("manual", "docs", "man", "help manual", "open manual"):
                        import webbrowser
                        manual_path = os.path.join(ROOT_DIR, "docs", "USER_MANUAL.html")
                        if os.path.exists(manual_path):
                            try:
                                webbrowser.open(f"file://{manual_path}")
                            except Exception:
                                pass
                            await websocket.send(json.dumps({"type": "system",
                                "data": f"[ERR0RS] 📖 Manual opened → file://{manual_path}\n"
                                        f"[ERR0RS] Or browse directly: http://127.0.0.1:{HTTP_PORT}/docs/USER_MANUAL.html"}))
                        else:
                            await websocket.send(json.dumps({"type": "system",
                                "data": "[ERR0RS] Manual not found. Try: ls docs/"}))
                        continue

                    # ── Zero-Day Training ─────────────────────────────────────
                    elif clean_cmd.lower().startswith("zeroday") and ZERODAY_AVAILABLE:
                        import asyncio as _asyncio_zd
                        _zd_loop = _asyncio_zd.get_event_loop()
                        def _zd_broadcast(evt):
                            try:
                                _asyncio_zd.run_coroutine_threadsafe(
                                    websocket.send(json.dumps(evt)), _zd_loop
                                )
                            except Exception as _bcast_err:
                                log.debug(f"zeroday broadcast failed: {_bcast_err}")
                        result = handle_zeroday_command(clean_cmd, _zd_broadcast)
                        await websocket.send(json.dumps({"type":"output","data":result}))
                        continue

                    # ── Agent commands → autonomous agent ────────────────
                    agent_match = None
                    import re as _re_agent
                    _agent_re = _re_agent.compile(
                        r'^(?:agent|autopilot|autonomous|auto|run agent)\s+'
                        r'(?P<target>\S+)'
                        r'(?:\s+(?P<goal>full_chain|web|network|ad|stealth|quick))?',
                        _re_agent.IGNORECASE
                    )
                    _stop_re = _re_agent.compile(r'^(?:stop agent|agent stop|stop autopilot)', _re_agent.IGNORECASE)

                    if _stop_re.match(clean_cmd):
                        if _active_agent:
                            _active_agent.stop("Operator requested stop")
                            _active_agent = None
                            await websocket.send(json.dumps({"type":"system","data":"[AGENT] Stopped."}))
                        else:
                            await websocket.send(json.dumps({"type":"system","data":"[AGENT] No agent running."}))
                        continue

                    elif clean_cmd.lower() in ("agent status", "agent info"):
                        if _active_agent:
                            status = _active_agent.status()
                            await websocket.send(json.dumps({"type":"system","data":json.dumps(status, indent=2)}))
                        else:
                            await websocket.send(json.dumps({"type":"system","data":"[AGENT] No agent running."}))
                        continue

                    else:
                        agent_match = _agent_re.match(clean_cmd)

                    if AGENT_AVAILABLE and agent_match:
                        ag_target = agent_match.group("target")
                        ag_goal   = agent_match.group("goal") or "full_chain"
                        model_name = CONV_ENGINE.model if CONV_ENGINE else "gemma3:1b"

                        await websocket.send(json.dumps({"type": "system",
                            "data": f"[ERR0RS] 🤖 Launching autonomous agent — target: {ag_target} | goal: {ag_goal}"}))

                        # Build broadcast function for this WS session
                        import asyncio as _asyncio_agent
                        _ag_loop = _asyncio_agent.get_event_loop()
                        def _ag_broadcast(evt):
                            try:
                                _asyncio_agent.run_coroutine_threadsafe(
                                    websocket.send(json.dumps(evt)), _ag_loop
                                )
                            except Exception:
                                pass

                        _active_agent = PentestAgent(
                            broadcast_fn=_ag_broadcast,
                            model=model_name,
                        )
                        _active_agent.start(target=ag_target, goal=ag_goal)
                        continue

                    # ── Conversational messages → streaming LLM chat ──────────
                    if CONV_ENGINE and is_conversational(clean_cmd):
                        conv_model = CONV_ENGINE.model if CONV_ENGINE else "llm"
                        await websocket.send(json.dumps({
                            "type": "system",
                            "data": f"[ERR0RS] 🧠 {conv_model} — generating response (first response may take ~10s while model loads)..."
                        }))
                        # Get operator state if available
                        op_state = None
                        try:
                            from src.core.operator import get_operator
                            op_state = get_operator().state
                        except Exception:
                            pass

                        # Stream tokens back to client
                        buffer = []
                        import asyncio as _asyncio

                        def _on_token(token):
                            buffer.append(token)
                            # Send every ~60 chars or newline for smooth streaming
                            combined = "".join(buffer)
                            if len(combined) >= 60 or "\n" in combined:
                                try:
                                    _asyncio.run_coroutine_threadsafe(
                                        websocket.send(json.dumps({
                                            "type": "chat_token",
                                            "data": combined
                                        })),
                                        _WS_LOOP
                                    ).result(timeout=5)
                                except Exception:
                                    pass
                                buffer.clear()

                        def _on_done(full_reply):
                            # Flush any remaining buffer
                            if buffer:
                                remaining = "".join(buffer)
                                try:
                                    _asyncio.run_coroutine_threadsafe(
                                        websocket.send(json.dumps({
                                            "type": "chat_token",
                                            "data": remaining
                                        })),
                                        _WS_LOOP
                                    ).result(timeout=5)
                                except Exception:
                                    pass
                                buffer.clear()
                            # Send completion marker
                            try:
                                _asyncio.run_coroutine_threadsafe(
                                    websocket.send(json.dumps({
                                        "type": "chat_done",
                                        "data": ""
                                    })),
                                    _WS_LOOP
                                ).result(timeout=5)
                            except Exception:
                                pass

                        # Run streaming in a thread so we don't block the WS loop
                        import threading as _threading
                        t = _threading.Thread(
                            target=CONV_ENGINE.chat_stream,
                            kwargs={
                                "user_msg":       clean_cmd,
                                "session_id":     str(session_id),
                                "operator_state": op_state,
                                "on_token":       _on_token,
                                "on_done":        _on_done,
                            },
                            daemon=True
                        )
                        t.start()
                        continue

                    # ── Non-conversational → normal route ────────────────
                    result = route_command(clean_cmd)
                    await websocket.send(json.dumps({
                        "type": "output",
                        "data": result.get("stdout") or result.get("error") or "No output"
                    }))
                    continue

                # ── Safety gate ───────────────────────────────────────
                gate = check_command(
                    final_cmd, tool=intent.get("tool") or "",
                    target=gate_target(intent.get("tool"), intent.get("target")),
                )
                if not gate.allowed:
                    await websocket.send(json.dumps({"type": "error", "data": gate.reason}))
                    await websocket.send(json.dumps({"type": "done",
                        "data": "[ERR0RS] Blocked by the safety gate."}))
                    continue

                # Emit the command being run
                await websocket.send(json.dumps({
                    "type": "system",
                    "data": f"[ERR0RS] Running: {final_cmd}"
                }))

                # Teach mode: emit full lesson BEFORE running
                if (teach_flag or intent.get("teach")) and TEACH_ENGINE and tool:
                    result = handle_teach_request(tool)
                    await websocket.send(json.dumps({
                        "type": "teach_block",
                        "data": result["stdout"]
                    }))
                    await websocket.send(json.dumps({
                        "type": "system",
                        "data": "[ERR0RS] Lesson complete. Now running the actual tool...\n" + "="*54
                    }))

                # Spawn with PTY if available (Linux/Kali)
                if LIVE_TERMINAL:
                    # Capture tool name in a closure so on_output can award XP
                    # when the process completes. We award here (not in
                    # LiveProcess itself) because LiveProcess is reused by
                    # other code paths that may not want progression effects.
                    _tool_for_xp = intent.get("tool") or (final_cmd.split()[0] if final_cmd.strip() else "")
                    _target_for_xp = intent.get("target") or ""

                    def on_output(event):
                        # Thread-safe send back to websocket
                        try:
                            loop = asyncio.new_event_loop()
                            loop.run_until_complete(websocket.send(json.dumps(event)))
                            loop.close()
                        except Exception:
                            pass
                        # ── Award XP on completion ─────────────────────────────
                        # LiveProcess emits {"type":"system","data":"[ERR0RS] Process complete."}
                        # when the tool exits. We hook that signal to fire the
                        # progression event — same approach as the mission
                        # stepper trigger in the frontend. Only award if we
                        # have a known tool name (skip shell one-liners).
                        try:
                            if (event.get("type") == "system"
                                and "Process complete" in str(event.get("data", ""))
                                and _tool_for_xp):
                                from src.core.progression import award_xp
                                # Only award for tools we know the engine
                                # tracks (run_nmap, run_nikto, etc.). Unknown
                                # tools no-op silently in award_xp.
                                award_xp(f"run_{_tool_for_xp}", _target_for_xp)
                        except Exception:
                            pass  # XP failures never break the user's tool flow

                    proc = LiveProcess(
                        command=final_cmd,
                        tool=tool,
                        target=intent.get("target") or "",
                        output_callback=on_output,
                        teach_mode=(teach_flag or intent.get("teach", False))
                    )
                    proc.start()

                else:
                    # Fallback: non-streaming shell (Windows dev mode)
                    result = run_shell(final_cmd, timeout=120)
                    for line in result["stdout"].split("\n"):
                        if line.strip():
                            await websocket.send(json.dumps({"type":"output","data":line}))
                    await websocket.send(json.dumps({"type":"system","data":"[ERR0RS] Done (non-streaming mode)."}))

    except Exception as e:
        import traceback as _tb
        log.error("[ws_terminal_handler] unhandled: %s", e); _tb.print_exc()
        try:
            await websocket.send(json.dumps({"type":"error","data":str(e)}))
        except Exception:
            pass
    finally:
        if proc and proc.is_running:
            proc.terminate()
        _ws_clients.pop(session_id, None)
        _active_demos.pop(session_id, None)   # clear any active demo state
        if NARRATOR and narrator:
            narrator.unregister_ws(websocket.send)


def start_ws_server():
    """Start the WebSocket server in its own thread/event loop"""
    if not WEBSOCKETS_OK:
        print("[ERR0RS] WebSocket server disabled — pip3 install websockets")
        return

    async def _serve():
        async with websockets.serve(ws_terminal_handler, HOST, WS_PORT):
            print(f"[ERR0RS] WebSocket terminal → ws://{HOST}:{WS_PORT}")
            await asyncio.Future()  # run forever

    def _thread():
        global _WS_LOOP
        _WS_LOOP = asyncio.new_event_loop()
        asyncio.set_event_loop(_WS_LOOP)
        _WS_LOOP.run_until_complete(_serve())

    t = threading.Thread(target=_thread, daemon=True)
    t.start()


# ═══════════════════════════════════════════════════════════════════════════
# HTTP SERVER — all original endpoints preserved + new /api/ws_info
# ═══════════════════════════════════════════════════════════════════════════

class ERR0RSHandler(SimpleHTTPRequestHandler):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(UI_DIR.resolve()), **kwargs)

    def log_message(self, format, *args): pass

    def log_error(self, format, *args):
        msg = format % args if args else str(format)
        # Suppress noisy non-errors
        if any(x in msg for x in ["BrokenPipe","Errno 32","Errno 104"]): return
        # Suppress 404s — static files browser auto-requests (favicon, manifests, etc.)
        # SimpleHTTPRequestHandler uses: "code 404, message File not found"
        if "404" in msg: return
        print(f"[ERR0RS] {msg}")

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        # Name our own pages only. "*" let any website read these responses.
        _origin = self.headers.get("Origin") if getattr(self, "headers", None) else None
        if _origin and origin_allowed(_origin, HTTP_PORT):
            self.send_header("Access-Control-Allow-Origin", _origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def guess_type(self, path):
        """Override to always declare UTF-8 for text types — prevents mojibake."""
        ctype = super().guess_type(path)
        if isinstance(ctype, str):
            if ctype.startswith("text/") and "charset" not in ctype:
                ctype = ctype + "; charset=utf-8"
        return ctype

    def _refuse_untrusted(self) -> bool:
        """Send a 403 and return True unless this request may use the server."""
        # Fetch-Site only matters for the API; following a link to a page is fine.
        site   = self.headers.get("Sec-Fetch-Site") if self.path.startswith("/api/") else None
        reason = refusal_reason(self.client_address[0], self.headers.get("Host"),
                                self.headers.get("Origin"), HTTP_PORT, site)
        if reason is None:
            return False
        log.warning("[security] refused %s %s: %s",
                    self.command, self.path.split("?")[0], reason)
        self.close_connection = True
        self._json({"status": "forbidden", "error": f"Refused: {reason}"}, 403)
        return True

    def do_OPTIONS(self):
        if self._refuse_untrusted(): return
        self.send_response(200); self.end_headers()

    def do_GET(self):
        if self._refuse_untrusted(): return
        try:
            if self.path in ("/health", "/api/health"):
                self._json({"status": "ok", "version": "3.0",
                            "phoenix": PHOENIX_BRIDGE, "narrator": NARRATOR,
                            "ports": {"http": HTTP_PORT, "ws": WS_PORT}})
            elif self.path == "/api/operator/state":
                try:
                    from src.core.operator import get_operator
                    self._json(get_operator().state.summary())
                except Exception as _e:
                    self._json({"status":"error","error":str(_e)})
            elif self.path == "/api/status":   self._json(self._status())
            elif self.path == "/api/phases": self._json(self._phases())
            elif self.path == "/api/tools":  self._json(self._tools_list())
            elif self.path == "/api/progression":
                try:
                    from src.core.progression import get_progression
                    self._json(get_progression().get_summary())
                except Exception as _pe:
                    self._json({"error": str(_pe), "xp": 0, "level": 0, "level_name": "SCRIPT KIDDIE"})
            elif self.path == "/api/agent/status":
                if _active_agent:
                    self._json(_active_agent.status())
                else:
                    self._json({"running": False, "state": None})
            elif self.path == "/api/agent/goals":
                self._json(GOALS if AGENT_AVAILABLE else {})
            elif self.path == "/api/recon/status":
                if _active_recon:
                    self._json(_active_recon.status())
                else:
                    self._json({"running": False})
            elif self.path == "/api/threat/status":
                if _threat_detector:
                    self._json(_threat_detector.status())
                else:
                    self._json({"running": False, "alerts": 0})
            elif self.path == "/api/zeroday/topics":
                if ZERODAY_AVAILABLE:
                    from src.core.zeroday_training import ZERODAY_CURRICULUM
                    self._json({"topics": list(ZERODAY_CURRICULUM.keys())})
                else:
                    self._json({"topics": []})
            elif self.path == "/api/onboarding":
                try:
                    from src.core.onboarding import is_first_run, get_onboarding_payload
                    if is_first_run():
                        self._json({"first_run": True, "payload": get_onboarding_payload()})
                    else:
                        self._json({"first_run": False})
                except Exception as _oe:
                    self._json({"first_run": False, "error": str(_oe)})
            elif self.path == "/api/mission/state":
                # Server-authoritative mission progress. Frontend pulls this
                # on every page load to render the Mission Coach (or hide it
                # when no mission is active). Includes joined step data so
                # the FE doesn't need to mirror onboarding.FIRST_MISSIONS.
                try:
                    from src.core.mission_state import get_full_state
                    self._json(get_full_state())
                except Exception as _me:
                    self._json({"error": str(_me)})
            elif self.path == "/api/mission/list":
                # All known missions for a "pick a mission" dashboard.
                try:
                    from src.core.mission_state import list_available_missions
                    self._json({"missions": list_available_missions()})
                except Exception as _me:
                    self._json({"missions": [], "error": str(_me)})

            elif self.path == "/api/profile":
                # Consolidated operator profile — name, skill, XP, level,
                # mission stats, lesson counts, toggle values. One call,
                # everything the Operator Profile panel needs.
                try:
                    from src.core.operator_profile import get_full_profile
                    self._json(get_full_profile())
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/ethics/status":
                # Per-launch ethics gate check. Returns whether THIS launcher
                # process has been acknowledged. Cleared on every restart so
                # the gate fires on every launch.
                try:
                    import os as _os
                    from src.core.operator_profile import is_ethics_ack_current, get_ethics_agreement_text
                    self._json({
                        "acknowledged":     is_ethics_ack_current(_os.getpid()),
                        "agreement":        get_ethics_agreement_text(),
                    })
                except Exception as _pe:
                    self._json({"acknowledged": False, "error": str(_pe)})

            elif self.path == "/api/lessons/state":
                # Lesson progress with full topic list joined in. Used by
                # the "Continue Lessons" button and the lessons-completed
                # badge in the Operator Profile panel.
                try:
                    from src.core.operator_profile import get_lesson_state
                    self._json(get_lesson_state())
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path.startswith("/api/tool_usage/"):
                # Real usage examples for the Arsenal INFO cards: summary,
                # 2-4 example invocations with explanations, and practical
                # OPSEC tips. Returns has_usage:false for tools not yet in
                # the KB so the FE can fall back to the tool's docs string.
                try:
                    from src.core.tool_usage import get_usage, list_usage_tools
                    tname = self.path.rsplit("/", 1)[-1].lower()
                    u = get_usage(tname)
                    if u:
                        self._json({"tool": tname, "has_usage": True, **u})
                    else:
                        self._json({"tool": tname, "has_usage": False,
                                    "covered": list_usage_tools()})
                except Exception as _ue:
                    self._json({"error": str(_ue)})

            elif self.path.startswith("/api/mentor/"):
                # SOC mentor JSON for a topic. Returns next_steps + opsec_tips
                # in structured form so the FE can render them as clickable
                # buttons / collapsible sections without re-parsing the
                # text-format lesson. Path: /api/mentor/<topic>
                try:
                    from src.core.soc_mentor import (
                        get_mentor, list_mentor_topics
                    )
                    topic = self.path.rsplit("/", 1)[-1].lower()
                    if topic == "":
                        # No topic = list all covered topics
                        self._json({"covered_topics": list_mentor_topics()})
                    else:
                        m = get_mentor(topic)
                        if not m:
                            self._json({
                                "topic": topic,
                                "has_mentor": False,
                                "covered_topics": list_mentor_topics(),
                            })
                        else:
                            self._json({
                                "topic":              topic,
                                "has_mentor":         True,
                                "tldr":               m["tldr"],
                                "noise_level":        m["noise_level"],
                                "noise_explanation":  m["noise_explanation"],
                                "prerequisites":      m.get("prerequisites", []),
                                "logical_next":       m["logical_next"],
                                "opsec_tips":         m["opsec_tips"],
                            })
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/host/local_ip":
                # Outbound interface IP — what to substitute for ATTACKER_IP
                # in BadUSB / reverse-shell payload templates. Uses the
                # UDP-socket trick (no packet actually sent) so it works
                # on whichever interface routes outbound (wlan0/eth0/tun0).
                attacker_ip = "127.0.0.1"
                try:
                    import socket as _sock
                    s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
                    s.connect(("1.1.1.1", 80))
                    attacker_ip = s.getsockname()[0]
                    s.close()
                except Exception:
                    pass
                self._json({"ip": attacker_ip})

            elif self.path == "/api/narrator/feed":
                try:
                    with open("/tmp/err0rs_live.log") as _lf:
                        lines = _lf.readlines()
                    self._json({"lines": lines[-100:], "total": len(lines)})
                except FileNotFoundError:
                    self._json({"lines": [], "total": 0, "note": "No narrator activity yet"})
            elif self.path.split("?")[0] == "/api/phoenix/status":
                if PHOENIX_BRIDGE:
                    self._json(phoenix_bridge_status())
                else:
                    self._json({"error": "Phoenix Bridge not loaded"})
            elif self.path.split("?")[0] == "/api/phoenix/tools":
                if PHOENIX_BRIDGE:
                    from urllib.parse import urlparse, parse_qs
                    _qs  = parse_qs(urlparse(self.path).query)
                    q    = _qs.get("q",   [""])[0]
                    cat  = _qs.get("cat", [""])[0]
                    if q:
                        self._json({"tools": phoenix_search_tools(q)})
                    elif cat:
                        from src.core.phoenix_bridge import get_tools_by_category
                        self._json({"tools": get_tools_by_category(cat)})
                    else:
                        all_t = phoenix_get_all_tools()
                        self._json({
                            "count": len(all_t),
                            "tools": list(all_t.values())[:100],
                            "note": "Use ?q=keyword to search or ?cat=category to filter"
                        })
                else:
                    self._json({"error": "Phoenix Bridge not loaded"})
            elif self.path.split("?")[0] == "/api/phoenix/killchain":
                if PHOENIX_BRIDGE:
                    self._json({"steps": get_juice_shop_killchain(), "target": JUICE_SHOP_TARGET})
                else:
                    self._json({"error": "Phoenix Bridge not loaded"})
            elif self.path == "/api/ws_info":
                self._json({"ws_url": f"ws://{HOST}:{WS_PORT}",
                            "ws_available": WEBSOCKETS_OK,
                            "live_terminal": LIVE_TERMINAL})
            elif self.path == "/api/payload_studio/snippets":
                self._payload_snippets()
            elif self.path.startswith("/api/payload_studio/payloads"):
                self._kb_payloads()
            elif self.path.startswith("/api/payload_studio/payload"):
                self._kb_payload_detail()
            # ── Terminal Bridge GET routes ─────────────────────────────────
            elif self.path == "/api/tool/registry":
                if TERMINAL_BRIDGE:
                    self._json(load_tool_registry())
                else:
                    self._json({"error": "Terminal Bridge not loaded"})
            elif self.path.startswith("/api/tool/panel/"):
                if TERMINAL_BRIDGE:
                    from urllib.parse import urlparse, parse_qs
                    parsed = urlparse(self.path)
                    tool   = parsed.path.split("/")[-1]
                    qs     = parse_qs(parsed.query)
                    target = qs.get("target", [""])[0]
                    self._json(get_tool_panel_data(tool, target))
                else:
                    self._json({"error": "Terminal Bridge not loaded"})
            elif self.path.startswith("/api/tool/preset"):
                if TERMINAL_BRIDGE:
                    from urllib.parse import urlparse, parse_qs
                    qs     = parse_qs(urlparse(self.path).query)
                    tool   = qs.get("tool",   [""])[0]
                    preset = qs.get("preset", [""])[0]
                    target = qs.get("target", [""])[0]
                    self._json(get_preset_command(tool, preset, target))
                else:
                    self._json({"error": "Terminal Bridge not loaded"})
            else: super().do_GET()
        except (BrokenPipeError, ConnectionResetError): pass

    def do_POST(self):
        if self._refuse_untrusted(): return
        try:
            length  = int(self.headers.get("Content-Length", 0))
            body    = self.rfile.read(length)
            payload = json.loads(body) if body else {}

            if self.path == "/api/onboarding/complete":
                try:
                    from src.core.onboarding import mark_onboarding_complete, save_preferences, load_preferences
                    from src.core.progression import award_xp
                    prefs = load_preferences()
                    prefs["agreed_to_tos"] = payload.get("agreed", True)
                    prefs["skill_level"]   = payload.get("skill_level", 0)
                    prefs["name"]          = payload.get("name", "Operator")
                    prefs["mode"]          = "guided" if prefs["skill_level"] <= 1 else "standard"
                    mark_onboarding_complete(prefs)
                    award_xp("daily_login", "first run")
                    self._json({"status": "ok", "mode": prefs["mode"], "xp_awarded": 10})
                except Exception as _oe:
                    self._json({"status": "error", "error": str(_oe)})

            elif self.path == "/api/mission/start":
                # Begin a mission. payload: {"mission_id": "web_recon"}
                # Resets any in-progress mission. Returns the full state so
                # the FE can render the Mission Coach immediately.
                try:
                    from src.core.mission_state import start_mission
                    mid = payload.get("mission_id", "web_recon")
                    self._json(start_mission(mid))
                except Exception as _me:
                    self._json({"error": str(_me)})

            elif self.path == "/api/mission/advance":
                # Frontend signals a tool completion. payload: {"tool": "nmap"}
                # Backend silently decides if it counts (wrong tool = no-op).
                # Returns the full updated state.
                try:
                    from src.core.mission_state import advance_mission
                    tool = payload.get("tool", "")
                    self._json(advance_mission(tool))
                except Exception as _me:
                    self._json({"error": str(_me)})

            elif self.path == "/api/mission/reset":
                # Wipe active mission state. Preserves completion history.
                # Useful for "restart this mission" or test reset.
                try:
                    from src.core.mission_state import reset_state
                    self._json(reset_state())
                except Exception as _me:
                    self._json({"error": str(_me)})

            elif self.path == "/api/mission/clear-celebration":
                # Frontend signals it has rendered the one-shot completion
                # celebration. Clears the just_completed flag so subsequent
                # page loads don't re-show the same celebration card.
                try:
                    from src.core.mission_state import clear_celebration
                    self._json(clear_celebration())
                except Exception as _me:
                    self._json({"error": str(_me)})

            elif self.path == "/api/mission/run-current-step":
                # Fire the active mission's CURRENT step verbatim, bypassing
                # the intent parser. Critical so the mission's carefully
                # crafted args (-sV -p 80,443,3000,8080 for nmap, full
                # wordlist path for gobuster) reach the tool unchanged
                # instead of being replaced by the Brain's generic defaults.
                #
                # Calls operator._run_tool directly with the parsed command:
                #   tool   = first token of command
                #   args   = remaining tokens
                #   target = mission_def.target or last token (best-effort)
                try:
                    from src.core.mission_state import get_full_state
                    from src.core.operator import get_operator
                    state = get_full_state()
                    step = state.get("current_step_data")
                    if not step:
                        self._json({"error": "no active mission step"})
                    else:
                        cmd_str = step.get("command", "")
                        parts = cmd_str.split()
                        if not parts:
                            self._json({"error": "empty mission command"})
                        else:
                            tool = parts[0]
                            args = parts[1:]
                            # Target: prefer mission_def.target, else last
                            # arg looking like a hostname/IP/URL
                            target = ""
                            mdef = state.get("mission_def") or {}
                            target = mdef.get("target") or ""
                            if not target:
                                # Best-effort: pick the last arg that doesn't
                                # start with '-' as the target
                                for a in reversed(args):
                                    if not a.startswith("-"):
                                        target = a
                                        break
                            result = get_operator()._run_tool(
                                tool, args, target,
                                reason=f"Mission step: {step.get('instruction', '')[:60]}"
                            )
                            # _run_tool returns {"status": "ok"/"question", "reply": ...}
                            # but it also appends to operator.state.history. Pull the
                            # latest ToolRun so the FE can see success/stderr/duration
                            # and decide whether to advance the mission step.
                            last_run = None
                            try:
                                hist = get_operator().state.history
                                if hist:
                                    lr = hist[-1]
                                    last_run = {
                                        "tool":       lr.tool,
                                        "success":    bool(lr.success),
                                        "returncode": lr.returncode,
                                        "duration":   round(lr.duration, 2),
                                        "stderr_tail": (lr.stderr or "")[-300:],
                                        "stdout_tail": (lr.stdout or "")[-300:],
                                        "findings_n": len(lr.findings or []),
                                    }
                            except Exception:
                                pass
                            self._json({
                                "status":   "ok",
                                "tool":     tool,
                                "args":     args,
                                "target":   target,
                                "result":   result,
                                "last_run": last_run,
                            })
                except Exception as _me:
                    import traceback
                    self._json({"error": str(_me), "traceback": traceback.format_exc()[:500]})

            elif self.path == "/api/ethics/agree":
                # Record per-launch ethics ack for the current launcher PID.
                # No payload needed — clicking the gate's button is the act
                # of agreement. Returns ack record for the FE to confirm.
                try:
                    import os as _os
                    from src.core.operator_profile import record_ethics_ack
                    self._json(record_ethics_ack(_os.getpid()))
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/lessons/mark":
                # payload: {"topic": "sqli", "status": "started|completed"}
                # Updates lesson progress. Returns the new full state so the
                # FE can refresh the "X/23 lessons" badge without a second call.
                try:
                    from src.core.operator_profile import mark_lesson
                    topic  = payload.get("topic", "")
                    status = payload.get("status", "started")
                    self._json(mark_lesson(topic, status))
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/profile/toggle":
                # payload: {"key": "teach_mode|auto_coach|beginner_mode", "value": bool}
                # Whitelisted setter — refuses arbitrary keys to keep prefs
                # tamper-resistant. Returns {ok, key, value} or {error}.
                try:
                    from src.core.operator_profile import set_toggle
                    key   = payload.get("key", "")
                    value = bool(payload.get("value", False))
                    self._json(set_toggle(key, value))
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/profile/reset":
                # Destructive. payload: {"confirm": true} required. Auto-backs
                # up the entire ~/.err0rs/ dir before wiping. Returns the
                # backup path so the FE can show it to the user (and so a
                # power user can restore manually if needed).
                try:
                    from src.core.operator_profile import reset_profile
                    confirm = bool(payload.get("confirm", False))
                    self._json(reset_profile(confirm))
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/progression/award":
                try:
                    from src.core.progression import award_xp
                    event   = payload.get("event", "ask_question")
                    context = payload.get("context", "")
                    result  = award_xp(event, context)
                    self._json(result)
                except Exception as _pe:
                    self._json({"error": str(_pe)})

            elif self.path == "/api/command":
                cmd = payload.get("command","").strip()
                self._json(route_command(cmd) if cmd else {"error":"empty command"})

            elif self.path == "/api/tool":
                tool   = payload.get("tool","").strip()
                target = payload.get("target","").strip()
                params = payload.get("params",{})
                if not tool: self._json({"error":"no tool"}); return
                self._json(run_tool_async(tool,target,params) if FRAMEWORK_LOADED and target
                           else run_shell(f"{tool} {target}", timeout=120,
                                          tool=tool, target=target))

            elif self.path == "/api/shell":
                cmd     = (payload.get("cmd") or payload.get("command","")).strip()
                timeout = payload.get("timeout", 60)
                self._json(run_shell(cmd, timeout) if cmd else {"error": "no cmd — send {cmd} or {command}"})

            # ── Terminal Bridge POST routes ────────────────────────────────
            elif self.path == "/api/terminal/launch":
                if TERMINAL_BRIDGE:
                    tool    = payload.get("tool","").strip()
                    target  = payload.get("target","").strip()
                    flags   = payload.get("flags", [])
                    fvals   = payload.get("flag_values", {})
                    command = payload.get("command") or build_command_from_flags(tool, target, flags, fvals)
                    spawn_result = spawn_terminal_with_command(command, tool)
                    self._json({
                        "status":  "launched" if "pid" in spawn_result
                                   else spawn_result.get("status", "error"),
                        "error":   spawn_result.get("error"),
                        "command": command,
                        "tool":    tool,
                        "target":  target,
                        "terminal_info": spawn_result,
                        "panel":   get_tool_panel_data(tool, target),
                    })
                else:
                    self._json({"error": "Terminal Bridge not loaded"})

            elif self.path == "/api/terminal/fire":
                if TERMINAL_BRIDGE:
                    command = payload.get("command","").strip()
                    tool    = payload.get("tool","")
                    if not command:
                        self._json({"error": "no command"}); return
                    result = spawn_terminal_with_command(command, tool)
                    if result.get("error"):
                        self._json({"status": result.get("status", "error"),
                                    "error": result["error"], "result": result})
                    else:
                        self._json({"status": "fired", "result": result})
                else:
                    self._json({"error": "Terminal Bridge not loaded"})

            elif self.path == "/api/teach":
                query = payload.get("query","").strip()
                if TEACH_ENGINE:
                    self._json(handle_teach_request(query))
                else:
                    self._json({"status":"error","stdout":"Teach engine not loaded"})

            elif self.path == "/api/payload_studio/explain":
                line  = payload.get("line","").strip()
                self._json(self._explain_line(line))

            elif self.path == "/api/payload_studio/suggest":
                code  = payload.get("code","")
                plat  = payload.get("platform","windows")
                last  = payload.get("last_line","")
                self._json(self._get_suggestions(code, plat, last))

            elif self.path == "/api/payload_studio/validate":
                code  = payload.get("code","")
                self._json(self._validate_ducky(code))

            elif self.path == "/api/payload_studio/spin_server":
                self._json(self._spin_server(payload))

            elif self.path == "/api/payload_studio/stop_server":
                stype = payload.get("type","")
                self._json(self._stop_server(stype))

            # ── Payload Studio: AI generate endpoint ─────────────────────────
            elif self.path == "/api/payload_studio/generate":
                self._json(self._generate_payload(payload))

            # ── Payload Studio: DuckyScript → CircuitPython convert ───────────
            elif self.path == "/api/payload_studio/convert":
                self._json(self._convert_payload(payload))

            # ── RP2040 / Pico BadUSB Programmer ──────────────────────────────
            elif self.path == "/api/rp2040":
                self._json(self._rp2040_handler(payload))

            elif self.path == "/api/rocketgod":
                try:
                    from src.tools.rocketgod import handle_rocketgod_request
                    self._json(handle_rocketgod_request(payload))
                except Exception as e:
                    self._json({"status":"error","error":str(e)})

            elif self.path == "/api/badusb":
                try:
                    from src.tools.badusb import route_badusb
                    self._json(route_badusb(payload))
                except Exception as e:
                    self._json({"status":"error","error":str(e)})

            elif self.path == "/api/phoenix/run":
                tool_name = payload.get("tool", "")
                args      = payload.get("args", [])
                timeout   = int(payload.get("timeout", 180))
                target_str = " ".join(str(a) for a in args[:2]) if args else ""
                if not tool_name:
                    self._json({"error": "tool name required"})
                elif PHOENIX_BRIDGE:
                    # ── NARRATOR: announce before firing ──────────────────
                    narrate_tool(tool_name, target_str)
                    import concurrent.futures as _cf
                    with _cf.ThreadPoolExecutor(max_workers=1) as _ex:
                        _fut = _ex.submit(phoenix_run_tool, tool_name, args, timeout)
                        try:
                            result = _fut.result(timeout=timeout + 10)
                            # ── NARRATOR: report outcome ───────────────────
                            if result.success:
                                lines = [l for l in result.stdout.splitlines() if l.strip()]
                                preview = lines[0][:80] if lines else "completed"
                                narrate(
                                    f"{tool_name.upper()} completed successfully in {result.duration:.1f}s",
                                    phase="success", tool=tool_name,
                                    finding=preview,
                                )
                            else:
                                narrate(
                                    f"{tool_name.upper()} finished with RC:{result.returncode}",
                                    phase="warning", tool=tool_name,
                                    detail=result.stderr[:100] if result.stderr else "",
                                )
                            self._json(result.to_dict())
                        except _cf.TimeoutError:
                            narrate(f"{tool_name.upper()} timed out after {timeout}s", phase="error", tool=tool_name)
                            self._json({"error": f"Tool timed out after {timeout}s", "tool": tool_name, "success": False})
                        except Exception as _te:
                            narrate(f"{tool_name.upper()} error: {_te}", phase="error", tool=tool_name)
                            self._json({"error": str(_te), "tool": tool_name, "success": False})
                else:
                    self._json({"error": "Phoenix Bridge not loaded"})

            elif self.path == "/api/killchain/run":
                # Launch the Juice Shop kill chain in a BACKGROUND thread so the
                # ~3-minute run doesn't block the single-threaded HTTP server
                # (which timed out the browser fetch -> NetworkError). Live output
                # and the completion summary already stream over the WebSocket.
                global _killchain_running
                if not PHOENIX_BRIDGE:
                    self._json({"error": "Phoenix Bridge not loaded"})
                elif _killchain_running:
                    self._json({"status": "already_running",
                                "message": "A kill chain is already in progress."})
                else:
                    target = payload.get("target", "localhost:3000")
                    _killchain_running = True

                    def _run_killchain_bg(target=target):
                        global _killchain_running
                        results = []
                        try:
                            steps = get_juice_shop_killchain()
                            log.info(f"Kill chain started — {len(steps)} steps against {target}")
                            ws_broadcast("system", f"[ERR0RS] 🔥 Kill chain started — {len(steps)} phases against {target}")
                            ws_broadcast("intel", f"TARGET: {target}", {"phase": "init", "tool": "killchain"})
                            for step in steps:
                                tool     = step["tool"]
                                raw_args = step.get("args", [])
                                args     = [str(a).replace("localhost:3000", target)
                                                  .replace("http://localhost:3000", f"http://{target}")
                                            for a in raw_args]
                                timeout  = step.get("timeout", 180)
                                phase    = step["phase"]
                                desc     = step.get("description","")
                                log.info(f"  [{phase}] Running {tool}...")
                                ws_broadcast("system",  f"[{phase.upper()}] ▶ {tool.upper()} — {desc[:60]}")
                                ws_broadcast("intel",   f"[{phase.upper()}] Running {tool}...", {"phase": phase, "tool": tool})
                                narrate_phase(phase, target)
                                narrate_tool(tool, target)
                                try:
                                    from src.core.live_terminal import get_operator_terminal
                                    get_operator_terminal().send_command(
                                        (f"{tool} " + " ".join(args)).strip(),
                                        tool=tool, execute=False,
                                    )
                                except Exception:
                                    pass
                                try:
                                    r = phoenix_run_tool(tool, args, timeout=timeout)
                                    d = r.to_dict()
                                    d["phase"]       = phase
                                    d["description"] = desc
                                    results.append(d)
                                    icon = "✅" if r.success else "⚠️"
                                    summary = f"{icon} {tool.upper()} rc={r.returncode} in {r.duration:.1f}s"
                                    log.info(f"  {summary}")
                                    ws_broadcast("output", f"\n{'─'*54}")
                                    ws_broadcast("output", summary)
                                    ws_broadcast("output", f"{'─'*54}")
                                    for line in r.stdout.splitlines()[:80]:
                                        if line.strip():
                                            ws_broadcast("output", line)
                                    if r.stderr and not r.success:
                                        ws_broadcast("output", f"STDERR: {r.stderr[:300]}")
                                    ws_broadcast("intel", summary, {"phase": phase, "tool": tool, "success": r.success})
                                except Exception as _ke:
                                    log.error(f"  ❌ {tool} error: {_ke}")
                                    ws_broadcast("error", f"{tool.upper()} failed: {_ke}")
                                    results.append({
                                        "tool": tool, "phase": phase, "description": desc,
                                        "success": False, "error": str(_ke),
                                        "stdout": "", "stderr": str(_ke),
                                        "returncode": -1, "duration": 0,
                                    })
                            log.info(f"Kill chain complete — {len(results)} steps finished")
                            ok_count = sum(1 for r in results if r.get("success"))
                            ws_broadcast("done",   f"[ERR0RS] ✅ Kill chain complete — {ok_count}/{len(results)} tools succeeded")
                            ws_broadcast("intel",  f"Kill chain done — {ok_count}/{len(results)} succeeded",
                                         {"phase": "complete", "tool": "killchain"})
                        except Exception as _kc_err:
                            log.error(f"Kill chain fatal: {_kc_err}", exc_info=True)
                            ws_broadcast("error", f"Kill chain fatal: {_kc_err}")
                        finally:
                            _killchain_running = False

                    threading.Thread(target=_run_killchain_bg, daemon=True, name="killchain").start()
                    self._json({"status": "started", "target": target})

            elif self.path == "/api/operator/receive":
                # ── Natural language operator endpoint ─────────────────────────
                #  POST {"msg": "run an nmap syn scan on 192.168.1.0/24"}
                #  → operator.receive() returns action + findings + suggestions
                try:
                    from src.core.operator import get_operator
                    msg = (payload.get("msg") or payload.get("message") or "").strip()
                    if not msg:
                        self._json({"status":"empty","reply":"Say something, operator."})
                    else:
                        # Detect long-running intents and offload to a thread.
                        # These would block the HTTP server for 60-120+ seconds.
                        import re as _re
                        _LONG_PATTERNS = [
                            r"\bsolve\s+juice[- ]?shop\s+(all|$)",   # "solve juice-shop all" or bare "solve juice-shop"
                            r"\bjuice[- ]?shop\s+all\b",             # "juice-shop all"
                            r"\brun\s+killchain\b",
                            r"\bauto\s+recon\b",
                        ]
                        _ml = msg.lower().strip()
                        _is_long = any(_re.search(p, _ml) for p in _LONG_PATTERNS)

                        op = get_operator()

                        if _is_long:
                            # Fire in background thread, broadcast results via WS
                            import concurrent.futures as _cf
                            import threading as _th
                            def _bg():
                                try:
                                    r = op.receive(msg)
                                    summary = r.get("reply", "Done")
                                    ws_broadcast("operator", summary, {"status": "complete", "data": r})
                                except Exception as _e:
                                    ws_broadcast("error", str(_e), {"status": "error"})
                            _th.Thread(target=_bg, daemon=True).start()
                            self._json({
                                "status": "running",
                                "reply": f"⚙️ Running in background — watch the live terminal for results. ({msg[:60]})",
                            })
                        else:
                            result = op.receive(msg)
                            self._json(result)
                except Exception as _opErr:
                    log.error(f"Operator error: {_opErr}", exc_info=True)
                    self._json({"status":"error","error": str(_opErr)})

            elif self.path == "/api/operator/state":
                # GET/POST the current operator state summary
                try:
                    from src.core.operator import get_operator
                    self._json(get_operator().state.summary())
                except Exception as _opErr:
                    self._json({"status":"error","error": str(_opErr)})

            elif self.path == "/api/operator/teach_mode":
                # Toggle or set teach mode: POST {"enabled": true|false} or POST {} to toggle
                try:
                    from src.core.operator import get_operator
                    op = get_operator()
                    if "enabled" in payload:
                        op.state.teach_mode = bool(payload["enabled"])
                    else:
                        op.state.teach_mode = not op.state.teach_mode
                    self._json({"teach_mode": op.state.teach_mode})
                except Exception as _tmErr:
                    self._json({"status": "error", "error": str(_tmErr)})

            elif self.path == "/api/explain/suggestion":
                # Stream WHY explanation for a suggestion card
                # POST {"tool": "enum4linux", "reason": "...", "args": [...]}
                try:
                    from src.core.operator import get_operator
                    from src.core.conversation_engine import get_engine
                    tool_name = payload.get("tool", "unknown")
                    reason    = payload.get("reason", "")
                    args_list = payload.get("args", [])
                    state     = get_operator().state
                    findings_ctx = (
                        ", ".join(f.value for f in state.findings[-3:])
                        if state.findings else "no findings yet"
                    )
                    prompt = (
                        f"In 2-3 sentences, explain WHY `{tool_name}` is the logical next step "
                        f"in this pentest right now. "
                        f"Reason given: {reason}. "
                        f"Target: {state.target or 'unknown'}. "
                        f"Recent findings: {findings_ctx}. "
                        f"Connect it to the attack chain — what does {tool_name} reveal that we need?"
                    )
                    def _tok(t): ws_broadcast("chat_token", t, {})
                    def _done(_): ws_broadcast("chat_done", "", {})
                    import threading as _th2
                    _th2.Thread(
                        target=get_engine().chat_stream,
                        kwargs={"user_msg": prompt, "session_id": "operator_cli",
                                "operator_state": state, "on_token": _tok, "on_done": _done},
                        daemon=True,
                    ).start()
                    self._json({"status": "streaming"})
                except Exception as _esErr:
                    self._json({"status": "error", "error": str(_esErr)})

            elif self.path == "/api/ollama":
                self._json(query_ollama(payload.get("prompt","").strip()))

            elif self.path == "/api/wizard":
                # Direct wizard request: { "tool": "nmap" }  OR  { "command": "scan for open ports" }
                tool = payload.get("tool", "").strip().lower()
                cmd  = payload.get("command", "").strip()
                if WIZARD_ENGINE:
                    if tool:
                        w = build_wizard_response(tool)
                    elif cmd:
                        key = detect_wizard(cmd)
                        w   = build_wizard_response(key) if key else None
                    else:
                        w = None
                    if w:
                        self._json({"status": "wizard", **w})
                    else:
                        self._json({"status": "error", "error": f"No wizard for: {tool or cmd}"})
                else:
                    self._json({"status": "error", "error": "Wizard engine not loaded"})

            elif self.path == "/api/wizard/run":
                # Execute a wizard option: { "tool": "nmap", "cmd": "nmap -F {target}", "target": "192.168.1.1" }
                tool   = payload.get("tool", "").strip()
                cmd    = payload.get("cmd", "").strip()
                target = payload.get("target", "").strip()
                if WIZARD_ENGINE and cmd:
                    final_cmd = apply_target(cmd, target) if target else cmd
                    self._json(run_shell(final_cmd, timeout=120, tool=tool or "shell", target=target))
                else:
                    self._json({"status": "error", "error": "Missing cmd or wizard engine not loaded"})

            elif self.path == "/api/flipper":
                action = payload.get("action", "studio")
                # Route evolution actions to the new Evolution Engine
                if action in ("evolve","detect","status","watch","level_up","upgrade"):
                    if FLIPPER_ENGINE:
                        self._json(run_flipper_evolution(action, payload))
                    else:
                        self._json({"status":"error","error":"Flipper Evolution Engine not loaded — check flipper_evolution.py"})
                elif FLIPPER_ENGINE:
                    # Legacy: BadUSB studio actions go to the old handler
                    self._json(handle_flipper_request(payload))
                else:
                    self._json({"status":"error","error":"Flipper engine not loaded"})

            elif self.path == "/api/flipper/evolve":
                # Convenience endpoint — always runs full evolution
                if FLIPPER_ENGINE:
                    self._json(run_flipper_evolution("evolve", payload))
                else:
                    self._json({"status":"error","error":"Flipper Evolution Engine not loaded"})

            elif self.path == "/api/flipper/status":
                # Quick status poll for the UI dashboard
                if FLIPPER_ENGINE:
                    self._json(run_flipper_evolution("status", payload))
                else:
                    self._json({"status":"ok","flipper_connected":False,"engine_loaded":False})

            elif self.path == "/api/hailo":
                if HAILO_ENGINE:
                    self._json(handle_hailo_request(payload))
                else:
                    self._json({
                        "status": "error",
                        "error":  "Hailo NPU module not loaded",
                        "fix":    "sudo bash scripts/install_hailo.sh",
                    })

            elif self.path == "/api/brain":
                # ERR0RS Native AI Brain — replaces mr7 entirely, 100% local
                if BRAIN_ENGINE:
                    self._json(handle_brain_request(payload))
                else:
                    self._json({"status":"error","error":"Brain engine not loaded — check Ollama"})

            elif self.path == "/api/bas":
                if BAS_ENGINE:
                    self._json(handle_bas_request(payload))
                else:
                    self._json({"status":"error","error":"BAS engine not loaded"})

            elif self.path == "/api/compliance":
                if COMPLIANCE_ENGINE:
                    self._json(handle_compliance_request(payload))
                else:
                    self._json({"status":"error","error":"Compliance mapper not loaded"})

            elif self.path == "/api/blue_team":
                # auto_harden / generate_report / pcap_interpreter
                if BLUE_TEAM_ENGINE:
                    self._json(handle_blue_team_request(payload))
                else:
                    self._json({"status":"error","error":"Blue Team toolkit not loaded"})

            elif self.path == "/api/harden":
                # Convenience alias: POST {"finding": "port 3306 open"} → remediation cmd
                if BLUE_TEAM_ENGINE:
                    finding = payload.get("finding", "").strip()
                    if not finding:
                        self._json({"status":"error","error":"No finding provided"})
                    else:
                        result = auto_harden(finding,
                                             prefer_ufw=payload.get("prefer_ufw", True))
                        self._json({"status":"ok", **result})
                else:
                    self._json({"status":"error","error":"Blue Team toolkit not loaded"})

            elif self.path == "/api/report":
                # Convenience alias: POST {"hours": 1, "client_name": "ACME"} → PDF audit
                if BLUE_TEAM_ENGINE:
                    result = generate_report(
                        hours         = payload.get("hours", 1),
                        output_path   = payload.get("output_path"),
                        client_name   = payload.get("client_name", "Confidential"),
                        tester_name   = payload.get("tester_name", "ERR0RS"),
                        include_harden= payload.get("include_harden", True),
                    )
                    self._json({"status":"ok", **result})
                else:
                    self._json({"status":"error","error":"Blue Team toolkit not loaded"})

            elif self.path == "/api/campaign":
                if CAMPAIGN_ENGINE:
                    self._json(handle_campaign_command(
                        payload.get("cmd","status"), payload
                    ))
                else:
                    self._json({"status":"error","error":"Campaign Manager not loaded"})

            elif self.path == "/api/killchain":
                if KILLCHAIN_ENGINE:
                    try:
                        self._json(handle_killchain_command(payload))
                    except Exception as e:
                        self._json({"status":"error","error":str(e)})
                else:
                    self._json({"status":"error","error":"Kill Chain engine not loaded"})

            elif self.path == "/api/pro_report":
                if PRO_REPORTER:
                    self._json(handle_report_command(payload))
                else:
                    self._json({"status":"error","error":"Professional Reporter not loaded"})

            elif self.path == "/api/credentials":
                if CRED_ENGINE:
                    action = payload.get("action","summary")
                    if action == "add":
                        e = cred_engine.add(**{k:v for k,v in payload.items() if k != "action"})
                        from dataclasses import asdict
                        self._json({"status":"ok","entry": asdict(e)})
                    elif action == "crack":
                        self._json({"status":"ok","result": cred_engine.crack_all(
                            payload.get("wordlist","/usr/share/wordlists/rockyou.txt")
                        )})
                    elif action == "spray":
                        self._json({"status":"ok","result": cred_engine.spray(
                            payload.get("targets",[]),
                            payload.get("service","smb"),
                        )})
                    elif action == "bulk":
                        n = cred_engine.add_bulk(
                            payload.get("lines",[]),
                            payload.get("source",""),
                        )
                        self._json({"status":"ok","added": n})
                    elif action == "analyze":
                        self._json({"status":"ok","analysis": cred_engine.analyze_patterns()})
                    else:
                        self._json({"status":"ok","summary": cred_engine.summary()})
                else:
                    self._json({"status":"error","error":"Credential Engine not loaded"})

            elif self.path == "/api/se":
                if SE_ENGINE:
                    self._json(handle_se_command(
                        payload.get("command","list"),
                        payload.get("params",{}),
                    ))
                else:
                    self._json({"status":"error","error":"SE Engine not loaded"})

            elif self.path == "/api/ai_threat":
                if AI_THREAT_ENGINE:
                    self._json(handle_ai_threat_command(
                        payload.get("command","list"),
                        payload.get("params",{}),
                    ))
                else:
                    self._json({"status":"error","error":"AI Threat Engine not loaded"})

            elif self.path == "/api/ctf":
                if CTF_ENGINE:
                    category = payload.get("category","")
                    self._json({"status":"ok","output": run_ctf(category)})
                else:
                    self._json({"status":"error","error":"CTF Solver not loaded"})

            elif self.path == "/api/opsec":
                if OPSEC_ENGINE:
                    topic = payload.get("topic","")
                    self._json({"status":"ok","output": run_opsec(topic)})
                else:
                    self._json({"status":"error","error":"OPSEC module not loaded"})

            elif self.path == "/api/postex":
                if POSTEX_ENGINE:
                    try:
                        from src.tools.postex.postex_module import PostExController
                        ctrl   = PostExController()
                        action = payload.get("action","full_report")
                        result = ctrl.run(action)
                        import dataclasses
                        self._json({"status":"ok","result": dataclasses.asdict(result)})
                    except Exception as e:
                        self._json({"status":"error","error":str(e)})
                else:
                    self._json({"status":"error","error":"Post-exploitation module not loaded"})

            elif self.path == "/api/privesc":
                if POSTEX_ENGINE:
                    try:
                        from src.tools.postex.privesc_module import PrivescController
                        ctrl   = PrivescController()
                        action = payload.get("action","all")
                        result = ctrl.run(action)
                        import dataclasses
                        self._json({"status":"ok","result": dataclasses.asdict(result)})
                    except Exception as e:
                        self._json({"status":"error","error":str(e)})
                else:
                    self._json({"status":"error","error":"Privesc module not loaded"})

            elif self.path == "/api/lateral":
                if POSTEX_ENGINE:
                    try:
                        import dataclasses, concurrent.futures, io, contextlib
                        from src.tools.postex.lateral_movement import LateralMovementController
                        action  = payload.get("action","smb_spray")
                        params  = payload.get("params",{})
                        dry_run = payload.get("dry_run", False)

                        # For scan/spray actions that run live tools, return wizard info
                        # instead of blocking — set dry_run=false to actually execute
                        LIVE_ACTIONS = {"smb_spray","pth","psexec","wmiexec",
                                        "kerberoast","dcsync","bloodhound"}
                        if action in LIVE_ACTIONS and dry_run:
                            from src.tools.postex.lateral_movement import LATERAL_WIZARD_MENU
                            self._json({"status":"ok","dry_run":True,
                                       "wizard": LATERAL_WIZARD_MENU,
                                       "message": f"Action '{action}' ready. Send dry_run=false to execute."})
                        else:
                            def _run_lat():
                                buf = io.StringIO()
                                with contextlib.redirect_stdout(buf):
                                    r = LateralMovementController().run(action, params)
                                return r, buf.getvalue()
                            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                                future = ex.submit(_run_lat)
                                result, _lat_log = future.result(timeout=7)
                            d = dataclasses.asdict(result)
                            d["_log"] = _lat_log[:500]
                            self._json({"status":"ok","result": d})
                    except concurrent.futures.TimeoutError:
                        self._json({"status":"ok","running":True,
                                   "message":"Lateral command running — use WebSocket terminal for live output"})
                    except Exception as e:
                        self._json({"status":"error","error":str(e)})
                else:
                    self._json({"status":"error","error":"Lateral movement module not loaded"})

            elif self.path == "/api/wireless":
                if WIRELESS_ENGINE:
                    try:
                        import dataclasses, concurrent.futures, io, contextlib
                        from src.tools.wireless.wireless_module import WirelessModule
                        action  = payload.get("action","scan")
                        params  = payload.get("params",{})
                        dry_run = payload.get("dry_run", False)

                        # Blocking actions: scan (30s), capture, deauth, crack, pmkid
                        LIVE_ACTIONS = {"scan","capture","deauth","crack","pmkid"}
                        if action in LIVE_ACTIONS and dry_run:
                            from src.tools.wireless.wireless_module import WIRELESS_WIZARD_MENU
                            self._json({"status":"ok","dry_run":True,
                                       "wizard": WIRELESS_WIZARD_MENU,
                                       "message": f"Action '{action}' ready. Send dry_run=false to execute."})
                        else:
                            # Shorten scan duration for API calls unless explicitly set
                            if action == "scan" and "duration" not in params:
                                params["duration"] = 5
                            def _run_wir():
                                buf = io.StringIO()
                                with contextlib.redirect_stdout(buf):
                                    r = WirelessModule().run(action, params)
                                return r, buf.getvalue()
                            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                                future = ex.submit(_run_wir)
                                result, _wir_log = future.result(timeout=7)
                            d = dataclasses.asdict(result)
                            d["_log"] = _wir_log[:500]
                            self._json({"status":"ok","result": d})
                    except concurrent.futures.TimeoutError:
                        self._json({"status":"ok","running":True,
                                   "message":"Wireless command running — use WebSocket terminal for live output"})
                    except Exception as e:
                        self._json({"status":"error","error":str(e)})
                else:
                    self._json({"status":"error","error":"Wireless module not loaded"})

            elif self.path == "/api/soc":
                action = payload.get("action","").strip()
                soc_cmds = {
                    "failed-logins": "grep 'Failed password' /var/log/auth.log 2>/dev/null | tail -30 || journalctl _SYSTEMD_UNIT=sshd 2>/dev/null | grep Failed | tail -30",
                    "active-conns":  "ss -tulpn && netstat -an 2>/dev/null | grep ESTABLISHED | head -30",
                    "open-ports":    "ss -tulpn | grep LISTEN",
                    "running-procs": "ps aux --sort=-%cpu | head -30",
                    "log-tail":      "tail -n 50 /var/log/auth.log /var/log/syslog 2>/dev/null || journalctl -n 50",
                    "who-online":    "who && last | head -20 && w",
                    "sudo-log":      "grep sudo /var/log/auth.log 2>/dev/null | tail -20 || journalctl | grep sudo | tail -20",
                    "firewall-rules":"iptables -L -n -v 2>/dev/null || ufw status verbose 2>/dev/null",
                    "cron-jobs":     "crontab -l 2>/dev/null; ls -la /etc/cron* 2>/dev/null",
                    "dns-cache":     "resolvectl statistics 2>/dev/null; cat /etc/hosts",
                    "volatility":    "volatility3 --info 2>/dev/null || echo 'volatility3 not installed'",
                }
                cmd = soc_cmds.get(action)
                if cmd:
                    result = run_shell(cmd, timeout=15)
                    # Auto-attach hardening recommendation if blue team engine available
                    if BLUE_TEAM_ENGINE and result.get("stdout"):
                        harden = auto_harden(action.replace("-", " ") + " " + result["stdout"][:200])
                        if harden.get("command"):
                            result["harden_cmd"]      = harden["command"]
                            result["harden_severity"] = harden["severity"]
                            result["harden_note"]     = harden["note"]
                            result["cis_ref"]         = harden.get("cis")
                    self._json(result)
                else:
                    self._json({"status":"error","error":f"Unknown SOC action: {action}"})

            else:
                self.send_response(404); self.end_headers()

        except (BrokenPipeError, ConnectionResetError):
            pass  # client disconnected mid-response — normal
        except Exception as e:
            log.warning(f"POST handler error: {e}", exc_info=True)
            try: self._json({"error": str(e)}, code=500)
            except Exception: pass

    def _json(self, data: dict, code: int = 200):
        def _safe(obj):
            """Fallback serializer — handles dataclasses, enums, sets, objects."""
            import dataclasses, enum
            if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
                return dataclasses.asdict(obj)
            if isinstance(obj, enum.Enum):
                return obj.value
            if isinstance(obj, set):
                return list(obj)
            if hasattr(obj, "__dict__"):
                return obj.__dict__
            return str(obj)
        try:
            body = json.dumps(data, default=_safe).encode()
        except Exception as e:
            body = json.dumps({"status": "error", "error": f"Serialization failed: {e}"}).encode()
        # Guard the whole write: if the client already closed the socket
        # (e.g. the browser gave up during a slow 30s LLM call, or the user
        # navigated away), the send_* / write calls raise BrokenPipeError /
        # ConnectionResetError. That's not a server fault — the response just
        # has nowhere to go. Swallow it so the handler thread doesn't crash
        # with a traceback in the log on every abandoned request.
        try:
            self.send_response(code)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client hung up before we could respond — nothing to do
        except Exception as _we:
            # Any other write failure: log quietly, don't propagate
            try:
                log.debug(f"_json write failed: {_we}")
            except Exception:
                pass

    # ── Payload Studio helpers ────────────────────────
    def _payload_snippets(self):
        try:
            from src.tools.payload_studio.snippets import SNIPPETS
            self._json({"status":"ok","snippets":SNIPPETS})
        except Exception as e:
            self._json({"status":"error","error":str(e)})

    def _kb_payloads(self):
        """
        GET /api/payload_studio/payloads
          ?limit=300
          &platform=all|windows|macos|linux|android|ios|cross
          &category=exfil|shell|persistence|...
          &search=<query>
          &collection=all|badusb_payloads|payloads_all_things
        """
        try:
            from urllib.parse import urlparse, parse_qs
            qs         = parse_qs(urlparse(self.path).query)
            limit      = int(qs.get("limit",      ["300"])[0])
            plat       = qs.get("platform",  ["all"])[0].strip().lower()
            cat        = qs.get("category",  [""])[0].strip().lower()
            search     = qs.get("search",    [""])[0].strip().lower()
            col_filter = qs.get("collection",["all"])[0].strip().lower()

            import chromadb
            KB_PATH = str(ROOT_DIR / "errors_knowledge_db")
            client  = chromadb.PersistentClient(path=KB_PATH)

            # Decide which collections to query
            ALL_COLS = ["payloads_all_things", "badusb_payloads"]
            COLLECTIONS = [c for c in ALL_COLS if col_filter in ("all", c)]

            all_results = []
            grand_total = 0

            for col_name in COLLECTIONS:
                try:
                    col   = client.get_collection(col_name)
                    total = col.count()
                    if total == 0:
                        continue

                    # Build ChromaDB where filter — combine category + platform
                    # BadUSB collection has real metadata fields; PATT uses category only
                    conditions = []
                    if cat and cat not in ("", "all"):
                        conditions.append({"category": {"$eq": cat}})
                    if plat and plat not in ("all", "") and col_name == "badusb_payloads":
                        conditions.append({"platform": {"$eq": plat}})

                    if len(conditions) == 0:
                        where = None
                    elif len(conditions) == 1:
                        where = conditions[0]
                    else:
                        where = {"$and": conditions}

                    # For platform filter on payloads_all_things, count without filter
                    # (no platform metadata there — we'll post-filter below)
                    count_where = where if col_name == "badusb_payloads" else (
                        {"category": {"$eq": cat}} if cat and cat not in ("","all") else None
                    )

                    if search:
                        resp = col.query(
                            query_texts=[search],
                            n_results=min(limit, total),
                            where=where,
                            include=["metadatas", "documents"],
                        )
                        metas = resp["metadatas"][0] if resp["metadatas"] else []
                        docs  = resp["documents"][0]  if resp["documents"]  else []
                        grand_total += len(metas)
                    else:
                        # For count: use a separate small query to get real filtered total
                        try:
                            if count_where:
                                count_resp = col.get(limit=1, where=count_where, include=[])
                                # ChromaDB doesn't have a count-with-filter API so
                                # estimate: get all IDs matching filter
                                all_ids_resp = col.get(limit=total, where=count_where, include=[])
                                filtered_total = len(all_ids_resp["ids"])
                            else:
                                filtered_total = total
                        except Exception:
                            filtered_total = total
                        grand_total += filtered_total

                        resp = col.get(
                            limit=min(limit, filtered_total if count_where else total),
                            where=where,
                            include=["metadatas", "documents"],
                        )
                        metas = resp["metadatas"] or []
                        docs  = resp["documents"]  or []

                    ids = resp["ids"] if not search else resp["ids"][0]

                    for uid, meta, doc in zip(ids, metas, docs):
                        # For payloads_all_things: post-filter by platform via text
                        if plat not in ("all","") and col_name == "payloads_all_things":
                            combined = (meta.get("path","") + meta.get("source","") + doc[:500]).lower()
                            plat_hints = {
                                "windows": ["windows","powershell","win32","winapi","ntlm"],
                                "linux":   ["linux","bash","unix","elf","proc/"],
                                "macos":   ["macos","darwin","osx","launchd"],
                                "android": ["android","apk","adb","dalvik"],
                                "ios":     ["ios","iphone","objc","swift","mobileconfig"],
                            }
                            hints = plat_hints.get(plat, [plat])
                            if not any(h in combined for h in hints):
                                continue

                        path = meta.get("path", "")

                        # BadUSB payloads have a 'title' field; PATT uses 'section'
                        title = (
                            meta.get("title")
                            or meta.get("section")
                            or (path.split("/")[-1].replace(".md","").replace(".txt","")
                                         .replace("_"," ").replace("-"," ").title())
                            or "Payload"
                        )

                        all_results.append({
                            "id":          uid,
                            "title":       title,
                            "category":    meta.get("category","unknown"),
                            "platform":    meta.get("platform",""),
                            "attack_type": meta.get("attack_type",""),
                            "source":      meta.get("source",""),
                            "author":      meta.get("author",""),
                            "mitre":       meta.get("mitre",""),
                            "path":        path,
                            "preview":     doc[:180] if doc else "",
                            "collection":  col_name,
                        })
                except Exception as col_err:
                    continue

            # Deduplicate by uid
            seen, deduped = set(), []
            for r in all_results:
                if r["id"] not in seen:
                    seen.add(r["id"])
                    deduped.append(r)

            self._json({"status":"ok", "results": deduped[:limit], "total": grand_total})

        except Exception as e:
            # Graceful fallback to static SNIPPETS so the tab isn't empty
            try:
                from src.tools.payload_studio.snippets import SNIPPETS
                flat = []
                for plat_key, items in SNIPPETS.items():
                    for s in items:
                        flat.append({
                            "id":       s.get("id",""),
                            "title":    s.get("title",""),
                            "category": s.get("category",""),
                            "source":   "snippets_fallback",
                            "preview":  s.get("code","")[:180],
                            "path":     "",
                            "mitre":    "",
                        })
                self._json({"status":"ok","results":flat,"total":len(flat),
                            "warning": f"ChromaDB unavailable ({e}), showing static snippets"})
            except Exception as e2:
                self._json({"status":"error","error":str(e),"results":[],"total":0})

    def _kb_payload_detail(self):
        """
        GET /api/payload_studio/payload?path=<encoded_path>&collection=<col>
        Returns full raw payload content.
        Priority:
          1. Exact file path on disk
          2. Fuzzy filename search under knowledge/badusb/
          3. ChromaDB document (extract DuckyScript portion)
        """
        try:
            from urllib.parse import urlparse, parse_qs, unquote
            qs       = parse_qs(urlparse(self.path).query)
            path     = unquote(qs.get("path",       [""])[0])
            col_name = qs.get("collection", ["payloads_all_things"])[0]

            if not path:
                self._json({"status":"error","error":"path param required"}); return

            # ── 1. Exact path on disk ─────────────────────────────────────
            candidate = ROOT_DIR / path
            if candidate.exists() and candidate.is_file():
                raw = candidate.read_text(encoding="utf-8", errors="replace")
                self._json({"status":"ok","path":path,"content":raw,"source":"file"})
                return

            # ── 2. Fuzzy search by filename under knowledge/badusb/ ───────
            fname = Path(path).name          # e.g. "Debug.txt" or "payload.txt"
            stem  = Path(path).stem          # e.g. "Debug"
            # Extract repo hint from path  "knowledge/badusb/REPO/..."
            parts = Path(path).parts
            repo_hint = parts[2] if len(parts) > 2 else ""
            badusb_root = ROOT_DIR / "knowledge" / "badusb"

            found_file = None
            # Search within repo dir first, then all of knowledge/badusb
            search_roots = []
            if repo_hint and (badusb_root / repo_hint).exists():
                search_roots.append(badusb_root / repo_hint)
            search_roots.append(badusb_root)

            for search_root in search_roots:
                # Exact filename match
                for f in search_root.rglob(fname):
                    found_file = f; break
                if found_file: break
                # Stem match (any extension)
                for f in search_root.rglob(f"{stem}.*"):
                    if f.suffix in (".txt", ".ducky", ".script"):
                        found_file = f; break
                if found_file: break

            if found_file:
                raw = found_file.read_text(encoding="utf-8", errors="replace")
                self._json({"status":"ok","path":str(found_file.relative_to(ROOT_DIR)),
                            "content":raw,"source":"file_fuzzy"})
                return

            # ── 3. ChromaDB fallback — extract DuckyScript from doc ───────
            import chromadb
            KB_PATH = str(ROOT_DIR / "errors_knowledge_db")
            client  = chromadb.PersistentClient(path=KB_PATH)
            try:
                col = client.get_collection(col_name)
            except Exception:
                self._json({"status":"error","error":f"collection '{col_name}' not found"})
                return

            resp = col.get(where={"path":{"$eq":path}}, include=["metadatas","documents"])
            if resp["documents"]:
                doc  = resp["documents"][0]
                meta = resp["metadatas"][0]
                raw  = self._extract_ducky_from_doc(doc)
                self._json({"status":"ok","path":path,"content":raw,
                            "metadata":meta,"source":"chromadb"})
                return

            self._json({"status":"error","error":f"not found: {path}"})

        except Exception as e:
            self._json({"status":"error","error":str(e)})

    def _extract_ducky_from_doc(self, doc: str) -> str:
        """Extract the DuckyScript payload lines from a ChromaDB document."""
        # After "PAYLOAD:\n" marker is cleanest
        if "\nPAYLOAD:\n" in doc:
            section = doc.split("\nPAYLOAD:\n", 1)[1].strip()
            # Skip === filename === headers inside the payload section
            lines = [l for l in section.split("\n")
                     if not re.match(r'^===\s.*\s===$', l.strip())]
            return "\n".join(lines).strip()

        # Otherwise walk line by line — grab from first DuckyScript keyword
        ducky_re = re.compile(
            r'^(REM|DELAY|STRING|STRINGLN|GUI|ENTER|CTRL|ALT|SHIFT|WINDOWS|'
            r'ATTACKMODE|DEFAULT_DELAY|REPEAT|ID|CAPSLOCK|ESCAPE|BACKSPACE|'
            r'DELETE|UPARROW|DOWNARROW|LEFTARROW|RIGHTARROW|F\d{1,2}|'
            r'HOME|END|PAGEUP|PAGEDOWN|INSERT|SPACE|TAB|PRINTSCREEN)\b'
        )
        lines       = doc.split("\n")
        out         = []
        in_payload  = False
        for line in lines:
            if not in_payload:
                if ducky_re.match(line.strip()):
                    in_payload = True
                    out.append(line)
            else:
                out.append(line)

        return "\n".join(out).strip() if out else doc



    def _explain_line(self, line: str) -> dict:
        try:
            from src.tools.payload_studio.payload_engine import get_line_explanation
            return {"status":"ok","explanation":get_line_explanation(line)}
        except Exception as e:
            return {"status":"error","error":str(e)}

    def _get_suggestions(self, code: str, platform: str, last_line: str) -> dict:
        try:
            from src.tools.payload_studio.payload_engine import get_suggestions
            sugs = get_suggestions(code, platform, last_line)
            return {"status":"ok","suggestions":sugs}
        except Exception as e:
            return {"status":"error","suggestions":[]}

    def _validate_ducky(self, code: str) -> dict:
        valid_cmds = {"REM","STRING","STRINGLN","DELAY","GUI","CTRL","ALT","SHIFT",
                      "ENTER","BACKSPACE","TAB","ESCAPE","DELETE","UPARROW","DOWNARROW",
                      "LEFTARROW","RIGHTARROW","HOME","END","PAGEUP","PAGEDOWN",
                      "CAPSLOCK","PRINTSCREEN","MENU","SPACE","WAIT_FOR_BUTTON_PRESS",
                      "HOLD","RELEASE","REPEAT","VAR","IF","WHILE","DEFINE",
                      "DEFAULT_DELAY","LOCALE","F1","F2","F3","F4","F5","F6",
                      "F7","F8","F9","F10","F11","F12"}
        errors = []
        for i, line in enumerate(code.split("\n"), 1):
            t = line.strip()
            if not t: continue
            cmd = t.split()[0].upper()
            if cmd not in valid_cmds:
                errors.append({"line":i,"msg":f"Unknown command: {cmd}"})
            if cmd == "DELAY":
                parts = t.split()
                if len(parts) < 2 or not parts[1].isdigit():
                    errors.append({"line":i,"msg":"DELAY requires a number (e.g. DELAY 500)"})
        return {"status":"ok","valid":len(errors)==0,"errors":errors,"line_count":len(code.split("\n"))}

    def _spin_server(self, payload: dict) -> dict:
        """Start a listener or HTTP server for a BadUSB/Flipper payload."""
        server_type = payload.get("type", "")
        port        = str(payload.get("port", "4444"))

        SERVER_CONFIGS = {
            "nc_listener": {
                "cmd":   ["nc", "-lvnp", port],
                "label": f"Netcat reverse-shell listener on :{port}",
            },
            "http_server": {
                "cmd":   ["python3", "-m", "http.server", port],
                "label": f"Python HTTP payload server on :{port}",
            },
        }

        cfg = SERVER_CONFIGS.get(server_type)
        if not cfg:
            return {"status": "error", "error": f"Unknown server type: {server_type}"}

        # Kill previous instance of same type if still alive
        old = _ACTIVE_SERVERS.get(server_type)
        if old and old.poll() is None:
            old.terminate()

        try:
            proc = subprocess.Popen(
                cfg["cmd"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            _ACTIVE_SERVERS[server_type] = proc

            # Resolve our outbound IP so the FE can substitute ATTACKER_IP
            # in the payload editor with a real value. Uses a UDP socket
            # trick — no packet is actually sent, the kernel just picks
            # the interface that WOULD reach the upstream IP. Works on Pi
            # whether on wlan0, eth0, or tun0 without us needing to know
            # which. Falls back to 127.0.0.1 if everything fails.
            attacker_ip = "127.0.0.1"
            try:
                import socket as _sock
                s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
                # 1.1.1.1 is just a routable address — no real connection
                # is opened with SOCK_DGRAM + no sendto.
                s.connect(("1.1.1.1", 80))
                attacker_ip = s.getsockname()[0]
                s.close()
            except Exception:
                pass

            return {
                "status":      "ok",
                "type":        server_type,
                "port":        port,
                "pid":         proc.pid,
                "label":       cfg["label"],
                "cmd":         " ".join(cfg["cmd"]),
                "attacker_ip": attacker_ip,   # FE substitutes in editor
            }
        except FileNotFoundError:
            return {"status": "error", "error": f"'{cfg['cmd'][0]}' not found — is it installed?"}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _stop_server(self, server_type: str) -> dict:
        proc = _ACTIVE_SERVERS.get(server_type)
        if not proc:
            return {"status": "error", "error": "No active server of that type"}
        try:
            proc.terminate()
            _ACTIVE_SERVERS.pop(server_type, None)
            return {"status": "ok", "stopped": server_type}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    # ── AI Payload Generator ──────────────────────────────────────────────────
    def _generate_payload(self, payload: dict) -> dict:
        """
        POST /api/payload_studio/generate
        Template match is instant. Ollama runs in a thread with 22s cap.
        Always returns within 25s — never blocks the HTTP thread.
        """
        import concurrent.futures
        try:
            from src.tools.badusb_studio.payload_generator import PayloadGenerator
            description   = payload.get("description", "").strip()
            target_os     = payload.get("target_os", "windows").strip()
            output_format = payload.get("output_format", "duckyscript").strip()

            if not description:
                return {"status": "error", "error": "description required"}

            # ── Instant template match — no I/O at all ────────────────────
            pg       = PayloadGenerator()                 # 0.3s (just checks ollama ping)
            template = pg._match_template(description, target_os)

            # If Ollama not available, return template immediately
            if not pg._ollama_available:
                script = template or pg._generic_stub(description, target_os)
                return {"status":"ok","script":script,"target_os":target_os,
                        "format":output_format,"lines":len(script.splitlines()),"ai_used":False}

            # ── Ollama in background thread — hard 22s timeout ─────────────
            script  = None
            ai_used = False

            def _gen():
                return pg._generate_ollama(description, target_os, output_format)

            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    result = ex.submit(_gen).result(timeout=22)
                    if result:
                        script  = result
                        ai_used = True
            except (concurrent.futures.TimeoutError, Exception):
                pass   # fall through to template

            if not script:
                script = template or pg._generic_stub(description, target_os)

            return {"status":"ok","script":script,"target_os":target_os,
                    "format":output_format,"lines":len(script.splitlines()),"ai_used":ai_used}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    # ── DuckyScript → CircuitPython converter ─────────────────────────────────
    def _convert_payload(self, payload: dict) -> dict:
        """
        POST /api/payload_studio/convert
        Body: { "code": "<duckyscript>", "target": "circuitpython" }
        Returns converted CircuitPython code ready to drop on CIRCUITPY drive.
        """
        try:
            from src.tools.badusb_studio.ducky_converter import DuckyConverter
            code   = payload.get("code", "").strip()
            target = payload.get("target", "circuitpython").strip()
            if not code:
                return {"status": "error", "error": "code required"}
            dc     = DuckyConverter()
            result = dc.convert(code, target=target)
            return result   # already {"status","output","target","lines"}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    # ── RP2040 / Pico BadUSB Programmer ───────────────────────────────────────
    def _rp2040_handler(self, payload: dict) -> dict:
        """
        POST /api/rp2040
        Body: { "action": "detect|flash_ducky|flash_circuitpython|flash_uf2|
                           wait|templates|get_template",
                "code":     "<duckyscript or circuitpython>",
                "filename": "code.py",
                "uf2_path": "/path/to/firmware.uf2",
                "template": "wifi_harvest",
                "timeout":  30 }
        """
        try:
            from src.tools.badusb_studio.rp2040_flasher import RP2040Flasher
            from src.tools.badusb_studio.ducky_converter import DuckyConverter
            from src.tools.badusb_studio.payload_generator import PayloadGenerator

            action  = payload.get("action", "detect").strip()
            flasher = RP2040Flasher()

            # ── detect ────────────────────────────────────────────────────────
            if action == "detect":
                info = flasher.get_device_info()
                status = flasher.detect_any_rp2040()
                return {"status": "ok", "device": status, "info": info}

            # ── flash DuckyScript payload (auto-converts to CircuitPython) ───
            elif action == "flash_ducky":
                code = payload.get("code", "").strip()
                if not code:
                    return {"status": "error", "error": "code required"}
                # Auto-detect drive mode: prefer pico-ducky (drop payload.txt),
                # fall back to CIRCUITPY (convert → CircuitPython)
                pico_drive = flasher.find_pico_ducky()
                if pico_drive:
                    result = flasher.flash_duckyscript_payload(code)
                    result["mode"] = "pico-ducky (payload.txt)"
                    return {"status": "ok" if result["success"] else "error", **result}
                else:
                    circ_drive = flasher.find_circuitpy()
                    if circ_drive:
                        dc = DuckyConverter()
                        conv = dc.convert(code, target="circuitpython")
                        if conv["status"] != "ok":
                            return conv
                        result = flasher.flash_circuitpython_payload(
                            conv["output"],
                            filename=payload.get("filename", "code.py")
                        )
                        result["mode"] = "circuitpython (converted)"
                        result["converted_lines"] = conv["lines"]
                        return {"status": "ok" if result["success"] else "error", **result}
                    else:
                        return {
                            "status": "error",
                            "error": "No RP2040 found. Hold BOOTSEL and plug in USB, "
                                     "or connect a flashed Pico.",
                            "hint": "Need firmware? Use action=flash_uf2 first."
                        }

            # ── flash raw CircuitPython code ──────────────────────────────────
            elif action == "flash_circuitpython":
                code     = payload.get("code", "").strip()
                filename = payload.get("filename", "code.py")
                if not code:
                    return {"status": "error", "error": "code required"}
                result = flasher.flash_circuitpython_payload(code, filename)
                return {"status": "ok" if result["success"] else "error", **result}

            # ── flash UF2 firmware ────────────────────────────────────────────
            elif action == "flash_uf2":
                uf2_path = payload.get("uf2_path", "").strip()
                if not uf2_path:
                    # List available UF2s from firmware dir
                    from pathlib import Path
                    fw_dir = Path(__file__).resolve().parents[2] / \
                             "src/tools/badusb_studio/firmware"
                    uf2s = list(fw_dir.glob("*.uf2"))
                    if not uf2s:
                        return {
                            "status": "error",
                            "error": "No UF2 firmware found.",
                            "hint": "Place .uf2 files in src/tools/badusb_studio/firmware/. "
                                    "Download pico-ducky from: "
                                    "https://github.com/dbisu/pico-ducky/releases"
                        }
                    return {"status": "ok", "available_firmware": [f.name for f in uf2s]}
                result = flasher.flash_uf2(uf2_path)
                return {"status": "ok" if result["success"] else "error", **result}

            # ── wait for device to appear ─────────────────────────────────────
            elif action == "wait":
                mode    = payload.get("mode", "any")
                timeout = int(payload.get("timeout", 30))
                result  = flasher.wait_for_device(mode=mode, timeout=timeout)
                return {"status": "ok", "result": result}

            # ── list payload templates ────────────────────────────────────────
            elif action == "templates":
                pg = PayloadGenerator()
                return {"status": "ok", "templates": pg.list_templates()}

            # ── get specific template ─────────────────────────────────────────
            elif action == "get_template":
                key = payload.get("template", "").strip()
                pg  = PayloadGenerator()
                script = pg.get_template(key)
                if script:
                    return {"status": "ok", "template": key, "script": script}
                return {"status": "error", "error": f"Template not found: {key}"}

            else:
                return {"status": "error", "error": f"Unknown action: {action}",
                        "valid_actions": ["detect","flash_ducky","flash_circuitpython",
                                          "flash_uf2","wait","templates","get_template"]}

        except Exception as e:
            import traceback
            return {"status": "error", "error": str(e),
                    "traceback": traceback.format_exc().splitlines()[-3:]}

    def _status(self) -> dict:
        import urllib.request as ur
        ollama_ok, ollama_models = False, []
        try:
            with ur.urlopen("http://localhost:11434/api/tags", timeout=2) as r:
                data = json.loads(r.read())
                ollama_models = [m["name"] for m in data.get("models",[])]
                ollama_ok = bool(ollama_models)
        except Exception as _ollama_err:
            log.debug(f"Ollama status check failed: {_ollama_err}")
        mcp_ok = subprocess.run(["which","mcp-server"],capture_output=True).returncode == 0
        return {"version":"3.0","framework":FRAMEWORK_LOADED,"ollama":ollama_ok,
                "ollama_models":ollama_models,"mcp":mcp_ok,"shell_access":True,
                "live_terminal":LIVE_TERMINAL,"websocket":WEBSOCKETS_OK,
                "ws_port":WS_PORT,"uptime":_uptime(),"platform":_platform(),
                "campaign_engine":  CAMPAIGN_ENGINE,
                "killchain_engine": KILLCHAIN_ENGINE,
                "pro_reporter":     PRO_REPORTER,
                "cred_engine":      CRED_ENGINE,
                "se_engine":        SE_ENGINE,
                "ai_threat_engine": AI_THREAT_ENGINE,
                "postex_engine":    POSTEX_ENGINE,
                "wireless_engine":  WIRELESS_ENGINE,
                "social_engine":    SOCIAL_ENGINE,
                "cloud_engine":     CLOUD_ENGINE,
                "ctf_engine":       CTF_ENGINE,
                "opsec_engine":     OPSEC_ENGINE,
                "blue_team_engine": BLUE_TEAM_ENGINE,
                "teach_engine":     TEACH_ENGINE,
                "hailo_engine":     HAILO_ENGINE,
                "hailo_npu":        hailo_available() if HAILO_ENGINE else False,
                "hailo_status":     hailo_status_line() if HAILO_ENGINE else "not loaded",
                "flipper_engine":   FLIPPER_ENGINE if 'FLIPPER_ENGINE' in globals() else False}

    def _phases(self) -> dict:
        return {"phases":[
            {"id":1,"name":"RECON","status":"done"},
            {"id":2,"name":"SCANNING","status":"active"},
            {"id":3,"name":"ENUMERATION","status":"pending"},
            {"id":4,"name":"EXPLOITATION","status":"pending"},
            {"id":5,"name":"POST-EXPLOIT","status":"pending"},
            {"id":6,"name":"REPORTING","status":"pending"},
        ]}

    def _tools_list(self) -> dict:
        tools = ["nmap","nikto","gobuster","sqlmap","hydra","hashcat",
                 "subfinder","nuclei","amass","metasploit","wpscan",
                 "crackmapexec","enum4linux","dirb","ffuf","wfuzz"]
        available = []
        for t in tools:
            binary = "msfconsole" if t == "metasploit" else t
            available.append({"name":t,
                "available":subprocess.run(["which",binary],capture_output=True).returncode==0})
        return {"tools":available}


# ── Utilities ─────────────────────────────────────────────────────────────────
def _uptime() -> str:
    try:
        with open("/proc/uptime") as f:
            secs = int(float(f.read().split()[0]))
        h,r = divmod(secs,3600); m,s = divmod(r,60)
        return f"{h:02d}:{m:02d}:{s:02d}"
    except Exception: return "N/A"

def _platform() -> str:
    try:
        with open("/proc/cpuinfo") as f:
            cpu = f.read()
        if "Raspberry Pi" in cpu:
            # Read actual RAM from /proc/meminfo
            try:
                with open("/proc/meminfo") as m:
                    kb = int(m.readline().split()[1])
                gb = round(kb / 1024 / 1024)
            except Exception:
                gb = 8
            return f"Raspberry Pi 5 {gb}GB"
    except Exception as _plat_err:
        log.debug(f"Platform detection failed: {_plat_err}")
    return "Kali Linux"

def check_ollama():
    import urllib.request, json as j, os
    _m = os.getenv("OLLAMA_MODEL", "")
    if not _m:
        try:
            with open("/proc/cpuinfo") as f:
                # Pi 5 verified — see docs/STRESS_TESTS/FINDINGS_2026-05-20.md
                _m = "gemma3:1b" if "Raspberry Pi" in f.read() else "qwen2.5-coder:32b"
        except Exception:
            _m = "qwen2.5-coder:32b"
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags",timeout=2) as r:
            models = [m["name"] for m in j.loads(r.read()).get("models",[])]
            if models: print(f"[ERR0RS] Ollama connected: {', '.join(models)}"); return True
        print(f"[ERR0RS] Ollama running but no models → ollama pull {_m}")
    except Exception:
        print(f"[ERR0RS] Ollama offline → sudo systemctl start ollama && ollama pull {_m}")
    return False

def check_ws_deps():
    if not WEBSOCKETS_OK:
        print("[ERR0RS] Install WebSocket support → pip3 install websockets")
        return False
    print(f"[ERR0RS] WebSocket ready → ws://{HOST}:{WS_PORT}")

    # ── Bump the sessions counter ──────────────────────────────────────────
    # Once per launcher boot, increment profile.json's sessions field.
    # Creates the file on first run / after a profile reset. Wrapped in
    # try/except so a profile-storage failure doesn't block startup.
    try:
        from src.core.operator_profile import bump_session_counter
        _p = bump_session_counter()
        print(f"[ERR0RS] Operator profile: session #{_p.get('sessions', 1)}")
    except Exception as _spe:
        print(f"[ERR0RS] Session counter bump failed: {_spe}")
    return True


# ═══════════════════════════════════════════════════════════════════════════
# BOOT
# ═══════════════════════════════════════════════════════════════════════════

def _free_port(port: int):
    """Kill any process holding the given TCP port so ERR0RS can always restart cleanly."""
    import socket, signal
    try:
        import subprocess as _sp
        result = _sp.run(
            ["lsof", "-ti", f":{port}"],
            capture_output=True, text=True
        )
        pids = [p.strip() for p in result.stdout.strip().splitlines() if p.strip()]
        for pid_str in pids:
            try:
                pid = int(pid_str)
                if pid != os.getpid():
                    os.kill(pid, signal.SIGTERM)
                    print(f"[ERR0RS] Freed port {port} — killed stale PID {pid}")
            except (ValueError, ProcessLookupError, PermissionError):
                pass
        if pids:
            import time as _t; _t.sleep(0.6)   # brief grace period
    except Exception:
        pass


def start_server():
    if not UI_DIR.exists() or not (UI_DIR/"index.html").exists():
        print(f"[ERR0RS] ERROR: UI not found at {UI_DIR}"); sys.exit(1)

    # Auto-free ports before binding — handles zombie ERR0RS processes
    _free_port(HTTP_PORT)
    _free_port(WS_PORT)

    # ── Boot the persistent operator terminal on the desktop ──────────────────
    if LIVE_TERMINAL:
        try:
            from src.core.live_terminal import OperatorTerminal
            _ot = OperatorTerminal.instance()
            if not _ot.is_alive():
                threading.Thread(target=_ot.spawn, daemon=True,
                                 name="operator-terminal").start()
                print("[ERR0RS] 🖥️  Operator terminal spawning on desktop...")
            else:
                print("[ERR0RS] 🖥️  Operator terminal already running")
        except Exception as _ote:
            print(f"[ERR0RS] Operator terminal unavailable: {_ote}")

    # SO_REUSEADDR — survive port-in-use after a crash/restart
    import socket
    class ReusableHTTPServer(HTTPServer):
        allow_reuse_address = True
        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            super().server_bind()

    server = ReusableHTTPServer((HOST, HTTP_PORT), ERR0RSHandler)
    url    = f"http://{HOST}:{HTTP_PORT}"
    print(f"[ERR0RS] Dashboard   → {url}")
    print(f"[ERR0RS] HTTP API    → {url}/api/command")
    print(f"[ERR0RS] Teach API   → {url}/api/teach")
    print(f"[ERR0RS] Shell API   → {url}/api/shell")
    if remote_access_enabled():
        print("[ERR0RS] ⚠️  ERRZ_ALLOWED_ORIGINS is set. If ERRZ_HOST is a network address,")
        print("[ERR0RS]     anyone on that network can run commands here. There is no login.")
    if WEBSOCKETS_OK:
        print(f"[ERR0RS] Live Term   → ws://{HOST}:{WS_PORT}")
    print(f"[ERR0RS] Ctrl+C to stop\n")

    # ── HTTP server in background daemon thread ───────────────────────────────
    http_thread = threading.Thread(target=server.serve_forever, daemon=True)
    http_thread.start()

    # ── WebSocket server in background daemon thread ──────────────────────────
    start_ws_server()

    # ── ERR0RS Operator Brain — wire ws_broadcast into the operator ──────────
    try:
        from src.core.operator import get_operator
        _op = get_operator()
        _op.set_broadcast(ws_broadcast)
        log.info("✅ Operator brain online — natural language + auto-chain ready")
    except Exception as _opE:
        log.warning(f"Operator brain failed to init: {_opE}")

    # Pre-warm the conversation engine model so first query is fast
    if CONV_ENGINE:
        import threading as _boot_t
        def _boot_warm():
            try:
                CONV_ENGINE._warmup()
            except Exception:
                pass
        _boot_t.Thread(target=_boot_warm, daemon=True).start()

    # ── Flipper watcher in background (non-blocking daemon) ───────────────────
    # Singleton guard — check both thread names AND a module-level flag
    if not getattr(start_flipper_watcher, '_started', False):
        running = [t.name for t in threading.enumerate()]
        if FLIPPER_ENGINE and callable(start_flipper_watcher) and "flipper-watcher" not in running:
            start_flipper_watcher()
            start_flipper_watcher._started = True

    # ── Open browser (DISPLAY=:0 ensures it appears on Pi desktop) ──────────
    try:
        import shutil, subprocess as _sp
        _env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
        _opened = False
        for _br in ["firefox", "chromium", "chromium-browser", "epiphany"]:
            if shutil.which(_br):
                _sp.Popen([_br, url], env=_env,
                          stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                          start_new_session=True)
                log.info(f"Browser opened: {_br} → {url}")
                _opened = True
                break
        if not _opened:
            log.warning("No browser found — open manually: " + url)
    except Exception as _be:
        log.warning(f"Browser open failed: {_be}")

    # ── Block main thread with clean Ctrl+C handling ──────────────────────────
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[ERR0RS] Shutdown. Stay safe operator.")
        server.shutdown()


# ── Demo mode flag ─────────────────────────────────────────────────────────
DEMO_MODE = "--demo" in __import__("sys").argv

try:
    from src.core.demo_mode import start_demo as _start_demo
    DEMO_AVAILABLE = True
except Exception as _de:
    DEMO_AVAILABLE = False

def main():
    O='\033[0;33m'; Y='\033[1;33m'; R='\033[0;31m'; C='\033[0;36m'; N='\033[0m'
    PURPLE='\033[0;35m'
    demo_tag = f"{PURPLE}  [DEMO MODE — localhost only]{N}\n" if DEMO_MODE else ""
    print(f"""
{O}  ███████╗██████╗ ██████╗  ██████╗ ██████╗ ███████╗{N}
{O}  ██╔════╝██╔══██╗██╔══██╗██╔═███╗██╔══██╗██╔════╝{N}
{Y}  █████╗  ██████╔╝██████╔╝██║██╔╝██████╔╝███████╗{N}
{Y}  ██╔══╝  ██╔══██╗██╔══██╗████╔╝ ██╔══██╗╚════██║{N}
{R}  ███████╗██║  ██║██║  ██║╚██████╔╝██║  ██║███████║{N}
{R}  ╚══════╝╚═╝  ╚═╝╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═╝╚══════╝{N}
{C}        AI PENTEST PLATFORM + SECURITY COACH  v3.2{N}
{O}  ═══════════════════════════════════════════════════{N}
{demo_tag}  {C}Root:{N}       {ROOT_DIR}
  {C}HTTP:{N}       http://{HOST}:{HTTP_PORT}
  {C}WebSocket:{N}  ws://{HOST}:{WS_PORT}
  {C}Live Term:{N}  {'YES - PTY streaming' if LIVE_TERMINAL else 'NO - install on Linux'}
  {C}WebSockets:{N} {'YES' if WEBSOCKETS_OK else 'NO - pip3 install websockets'}
  {C}Conv Engine:{N}{'YES - streaming LLM chat' if CONV_ENGINE else 'NO'}
  {C}Teach Engine:{N}{'YES - ' + str(TEACH_TOPIC_COUNT) + ' topics offline' if TEACH_ENGINE else 'NO'}
  {C}Demo Mode:{N}  {'YES - run: python3 src/ui/errorz_launcher.py --demo' if not DEMO_MODE else 'ACTIVE'}
{O}  ═══════════════════════════════════════════════════{N}
""")
    check_ollama()
    check_ws_deps()

    # ── OPERATE tier attestation gate ────────────────────────────────
    # If user has ERR0RS_OPERATOR_TIER=operate but no acceptance record
    # on file, prompt them to accept before any sockets open. If they
    # decline, we degrade gracefully to EXPLORE for this session rather
    # than refuse to start — same product, fewer features.
    try:
        from src.security.operator_tier import (
            current_tier, OperatorTier, has_valid_attestation,
            ensure_attestation, tier_summary,
        )
        _tier = current_tier()
        _summary = tier_summary()
        # Always show a one-line tier banner so the user knows what mode they're in
        _banner_lab = " + LAB_MODE" if _summary['lab_mode'] else ""
        print(f"  {C}Tier:{N}       {_tier.label()}{_banner_lab}")
        if _summary.get('has_attestation'):
            print(f"  {C}Attested:{N}   {_summary.get('acceptance_at')}")

        if _tier == OperatorTier.OPERATE and not has_valid_attestation():
            print()
            print(f"{Y}  ⚠  OPERATE tier requested but no attestation on file.{N}")
            print(f"  Showing the one-time attestation prompt now.")
            print(f"  Decline = downgrade to EXPLORE for this session (no restart needed).")
            accepted = ensure_attestation(interactive=True)
            if not accepted:
                # Force the env var down for this process so downstream
                # tier checks see EXPLORE, not OPERATE.
                import os as _os_tier
                _os_tier.environ['ERR0RS_OPERATOR_TIER'] = 'explore'
                print(f"{Y}  Continuing in EXPLORE mode. "
                      f"Restart with attestation accepted to enable OPERATE.{N}")
    except ImportError:
        # operator_tier not yet on disk (very early dev installs) — skip
        pass
    except Exception as _e:
        print(f"{Y}  ⚠ tier check failed ({type(_e).__name__}: {_e}) — continuing{N}")

    start_server()


if __name__ == "__main__":
    main()
