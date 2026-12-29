"""
ERR0RS ULTIMATE — Pre-execution Safety Gate
═══════════════════════════════════════════════════════════════════

This is the SINGLE chokepoint every tool execution passes through.
`BaseTool.execute()` and `BasePlugin.stream()` both call
`check_tool_execution()` at the very top of their work — before
spawning any subprocess.

DESIGN PRINCIPLES:
  1. Fail closed — if we can't prove the target is authorized, refuse.
  2. Lab mode is OPT-IN — must be explicitly enabled in .env, prints
     a clear banner every session, and only applies to localhost +
     RFC1918 + explicitly-marked-lab targets.
  3. Authorization can come from three sources, in priority order:
       a) An active record in ~/.err0rs/authorization.json (real engagements)
       b) Lab-mode + target is in a lab range (localhost, RFC1918,
          explicitly listed in ERR0RS_LAB_TARGETS env var)
       c) The user just got asked and approved (interactive prompt
          — only when stdin is a real TTY)
  4. Refusals are LOUD and HELPFUL — tell the user exactly why,
     and exactly how to authorize legally.

WHY THIS MATTERS:
  Unauthorized access to computer systems violates the Computer Fraud
  and Abuse Act (18 U.S.C. § 1030) in the United States, and
  equivalent statutes worldwide. CFAA does NOT care about the user's
  age, intent, or skill level. ERR0RS is built for students from
  age 12 up. The gate prevents a curious teenager from accidentally
  committing a federal felony.

  This is not paranoia. This is engineering for the failure mode our
  architecture document explicitly warned about:
  "A 12-year-old running real pen-test tools against real targets
   is a legal disaster. CFAA does not care about age."

USAGE in base classes:
    from src.security.gate import check_tool_execution

    decision = check_tool_execution(
        tool_name="nmap",
        target="example.com",
        command="nmap -sV example.com",
    )
    if not decision.allowed:
        # Refuse, emit a tool.blocked event, return early
        return ...
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import shlex
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .authorization import AuthorizationManager, target_host
from .guardrails import EthicalGuardrails

log = logging.getLogger(__name__)

# ── Module-level singletons ──────────────────────────────────────────────
# We use a singleton pattern (not a global mutable) so:
#   - The same authorization records are visible to every code path
#   - Tests can override by calling _reset_for_testing()
#   - Lazy-loaded so importing this module doesn't read files

_auth_lock = threading.Lock()
_auth_manager: Optional[AuthorizationManager] = None
_guardrails:   Optional[EthicalGuardrails] = None

# Where authorization records live. Defaults to ~/.err0rs/ so they
# survive across runs and don't pollute the repo. Override via env
# for tests or per-engagement isolation.
DEFAULT_AUTH_FILE = Path.home() / ".err0rs" / "authorization.json"


def _get_managers():
    """Lazy-init the singleton managers."""
    global _auth_manager, _guardrails
    with _auth_lock:
        if _auth_manager is None:
            auth_path = Path(os.environ.get("ERR0RS_AUTH_FILE", str(DEFAULT_AUTH_FILE)))
            auth_path.parent.mkdir(parents=True, exist_ok=True)
            _auth_manager = AuthorizationManager(str(auth_path))
            _guardrails   = EthicalGuardrails(_auth_manager)
        return _auth_manager, _guardrails


# ── Lab mode helpers ─────────────────────────────────────────────────────

# Targets that are considered safe to test in lab mode without an
# explicit authorization record. These are localhost, link-local,
# and the RFC1918 private ranges (10/8, 172.16/12, 192.168/16).
# Plus IPv6 equivalents.
_LAB_NETS = [
    ipaddress.ip_network("127.0.0.0/8"),       # IPv4 localhost
    ipaddress.ip_network("10.0.0.0/8"),        # RFC1918 class A
    ipaddress.ip_network("172.16.0.0/12"),     # RFC1918 class B
    ipaddress.ip_network("192.168.0.0/16"),    # RFC1918 class C
    ipaddress.ip_network("169.254.0.0/16"),    # link-local IPv4
    ipaddress.ip_network("::1/128"),           # IPv6 localhost
    ipaddress.ip_network("fc00::/7"),          # IPv6 unique-local
    ipaddress.ip_network("fe80::/10"),         # IPv6 link-local
]

_LAB_HOSTNAMES = {
    "localhost", "ip6-localhost", "ip6-loopback",
}


def _is_lab_target(target: str) -> bool:
    """Return True if `target` is a localhost, RFC1918, or explicitly
    listed lab target.

    Handles:
      - Bare IPs:        127.0.0.1, 10.0.0.5
      - Localhost names: localhost
      - URLs:            http://192.168.1.1:8080/path  → strips to IP
      - Hostnames in ERR0RS_LAB_TARGETS env var (comma-separated)
    """
    if not target:
        return False

    cleaned = target_host(target)
    if not cleaned:
        return False

    if cleaned in _LAB_HOSTNAMES:
        return True

    # Check ERR0RS_LAB_TARGETS env var — comma-separated list of
    # explicit lab targets (e.g. for a deliberate-vuln VM at a non-
    # RFC1918 address inside a corporate network)
    explicit = os.environ.get("ERR0RS_LAB_TARGETS", "")
    if explicit:
        explicit_set = {t.strip().lower() for t in explicit.split(",") if t.strip()}
        if cleaned in explicit_set:
            return True

    # An IP or a CIDR range. A range must sit entirely inside a lab network,
    # otherwise 10.0.0.0/1 would quietly include half the internet.
    try:
        net = ipaddress.ip_network(cleaned)
    except ValueError:
        return False   # Bare hostname like "example.com" → NOT a lab target
    return any(net.version == lab.version and net.subnet_of(lab) for lab in _LAB_NETS)


def _lab_mode_enabled() -> bool:
    """Lab mode is opt-in. Set ERR0RS_LAB_MODE=1 in .env to enable."""
    return os.environ.get("ERR0RS_LAB_MODE", "0").strip() in ("1", "true", "yes", "on")


_lab_banner_shown = False


def _show_lab_banner_once():
    """Print a one-time banner so the user always knows lab mode is on."""
    global _lab_banner_shown
    if _lab_banner_shown:
        return
    _lab_banner_shown = True
    sys.stderr.write(
        "\n"
        "╔══════════════════════════════════════════════════════════════════╗\n"
        "║  ⚠️   ERR0RS LAB MODE IS ACTIVE                                  ║\n"
        "║                                                                  ║\n"
        "║  Tools may execute against localhost, RFC1918 ranges, and        ║\n"
        "║  any target listed in ERR0RS_LAB_TARGETS without an explicit     ║\n"
        "║  authorization record. NEVER use lab mode against real systems   ║\n"
        "║  you don't own. Unauthorized access is a federal crime under     ║\n"
        "║  CFAA (18 U.S.C. § 1030) and equivalent worldwide statutes.      ║\n"
        "║                                                                  ║\n"
        "║  Disable: unset ERR0RS_LAB_MODE in .env                          ║\n"
        "╚══════════════════════════════════════════════════════════════════╝\n"
        "\n"
    )
    sys.stderr.flush()


# ── The public gate ──────────────────────────────────────────────────────

@dataclass
class GateDecision:
    """Outcome of a pre-execution check.

    `allowed`  : bool      — proceed (True) or refuse (False)
    `reason`   : str       — human-readable explanation (always set)
    `source`   : str       — what authorized this (or what blocked it):
                             'authorization' | 'lab_mode' | 'blocked_command'
                             | 'no_authorization' | 'dangerous_pattern'
    `risk`     : str       — risk tier of the tool, if known
    """
    allowed: bool
    reason:  str
    source:  str
    risk:    str = "unknown"


def check_tool_execution(
    tool_name: str,
    target: str,
    command: str,
    context: Optional[dict] = None,
) -> GateDecision:
    """
    The single safety gate. Called from BaseTool.execute() and
    BasePlugin.stream() at the very top, before any subprocess work.

    Returns a GateDecision. Callers MUST honor `.allowed` — if False,
    they MUST NOT spawn the subprocess. The base classes additionally
    emit a `tool.blocked` event so the UI shows clear feedback.

    Args:
        tool_name : "nmap", "sqlmap", etc. — used for risk classification
        target    : the host/URL being attacked. Empty string is allowed
                    for tools that don't take a target (e.g. local hashcat)
        command   : the full shell command — checked for blocked patterns
        context   : optional dict of additional info (unused today, here
                    for future expansion without breaking the signature)

    Authorization sources, in priority order:
      1. Authorization record in ~/.err0rs/authorization.json
      2. Lab mode (ERR0RS_LAB_MODE=1) + target is in a lab range
      3. (No interactive prompt today — that's a v3.8 follow-up)
    """
    auth_mgr, guardrails = _get_managers()

    # ── First: dangerous-pattern check (independent of authorization) ───
    # Some commands are never allowed, even with authorization.
    # `rm -rf /`, `dd if=...`, `mkfs`, etc. — see BLOCKED_PATTERNS in guardrails.py
    pattern_ok, pattern_reason = guardrails._check_blocked_commands(command)
    if not pattern_ok:
        return GateDecision(
            allowed=False,
            reason=pattern_reason,
            source="dangerous_pattern",
        )

    # ── Second: tools that operate on local data only need no target auth ──
    # If no target was provided, we trust the tool is operating locally
    # (e.g. `hashcat` on a local hash file, `john` on a local file).
    # Pattern-check above still applies.
    risk = guardrails.TOOL_RISK_LEVELS.get(tool_name, "unknown") if hasattr(
        guardrails, "TOOL_RISK_LEVELS"
    ) else "unknown"
    # TOOL_RISK_LEVELS is module-level in guardrails.py; import it directly
    from .guardrails import TOOL_RISK_LEVELS
    risk = TOOL_RISK_LEVELS.get(tool_name, "unknown")

    if not target or not target.strip():
        return GateDecision(
            allowed=True,
            reason="No remote target — local-only tool execution",
            source="no_target",
            risk=risk,
        )

    # ── Third: check the authorization manager ───────────────────────────
    if auth_mgr.is_target_authorized(target):
        auth_record = auth_mgr.get_active_authorization(target)
        client = auth_record.get("client_name", "unknown") if auth_record else "unknown"
        return GateDecision(
            allowed=True,
            reason=f"Target authorized under engagement for '{client}'",
            source="authorization",
            risk=risk,
        )

    # ── Fourth: lab mode (opt-in, only for lab ranges) ───────────────────
    if _lab_mode_enabled() and _is_lab_target(target):
        _show_lab_banner_once()
        return GateDecision(
            allowed=True,
            reason=f"Lab mode: {target} is in a permitted lab range",
            source="lab_mode",
            risk=risk,
        )

    # ── Refused — build a helpful error message ──────────────────────────
    msg_lines = [
        f"❌ AUTHORIZATION REQUIRED: target '{target}' is not covered.",
        "",
        "Pen-testing without written authorization is a federal crime under",
        "the Computer Fraud and Abuse Act (18 U.S.C. § 1030).",
        "",
        "You have two ways to proceed:",
        "",
        "  1. Create an authorization record for this engagement:",
        "       see 'Option 2' in docs/SAFETY_GATE.md",
        "",
        "  2. If you OWN the target (lab VM, your own machine), enable lab mode:",
        "       Add to .env:   ERR0RS_LAB_MODE=1",
        "       (Lab mode auto-allows localhost + RFC1918 + ERR0RS_LAB_TARGETS)",
        "",
        "Never test systems you don't own or have written permission to test.",
    ]
    return GateDecision(
        allowed=False,
        reason="\n".join(msg_lines).replace("{tgt}", target),
        source="no_authorization",
        risk=risk,
    )


# For these tools the "target" is a hash, a file or a search term, not a host.
LOCAL_INPUT_TOOLS = {"hashcat", "john", "searchsploit"}


def gate_target(tool_name: Optional[str], target: Optional[str]) -> str:
    """The target the gate should judge: empty when the tool attacks no host."""
    if (tool_name or "").lower() in LOCAL_INPUT_TOOLS:
        return ""
    return target or ""


# ── Checking a whole command line ────────────────────────────────────────

# Tools that reach out to a target. If one of these runs and we can't tell
# what it is aimed at, refuse instead of guessing.
NETWORK_TOOLS = {
    "nmap", "masscan", "rustscan", "naabu", "nikto", "gobuster", "ffuf", "wfuzz",
    "feroxbuster", "dirb", "dirsearch", "whatweb", "nuclei", "sqlmap", "wpscan",
    "dalfox", "xsstrike", "hydra", "medusa", "ncrack", "patator", "subfinder",
    "amass", "theharvester", "dnsrecon", "dnsenum", "fierce", "enum4linux",
    "enum4linux-ng", "crackmapexec", "netexec", "nxc", "smbclient", "smbmap",
    "rpcclient", "evil-winrm", "kerbrute", "autorecon", "commix", "httpx",
}

# Words that run another command. The real tool comes after them.
_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "timeout", "nice", "stdbuf",
             "proxychains", "proxychains4", "exec"}

_FILE_EXTENSIONS = (
    "txt|lst|json|jsonl|xml|html?|csv|log|md|pdf|py|rb|sh|pl|js|php|aspx?|jsp|conf|"
    "cfg|ini|ya?ml|nse|rules?|gz|zip|tar|bak|db|sqlite|out|gnmap|nmap|pcap|pcapng|"
    "cap|hccapx|hash|hashes|pem|key|crt|jar|exe|elf|bin|png|jpe?g"
)
_TARGET_RE = re.compile(
    r"""(?P<url>[a-z][a-z0-9+.\-]*://[^\s'"<>|;,]+)
      | (?<![\w./\-])(?P<ip>\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?)(?![\w.])
      | (?<![\w./\-])(?P<host>localhost|(?:[a-z0-9_](?:[a-z0-9_\-]*[a-z0-9])?\.)+[a-z][a-z0-9\-]*[a-z0-9])
        (?![\w\-(])""",
    re.IGNORECASE | re.VERBOSE,
)


def find_targets(command: str) -> list:
    """Every URL, IP and hostname in a command line, skipping file names."""
    found = []
    for m in _TARGET_RE.finditer(command):
        value = m.group(0)
        if m.group("host") and re.search(rf"\.(?:{_FILE_EXTENSIONS})$", value, re.I):
            continue
        if value != "0.0.0.0":            # "listen everywhere", not a target
            found.append(value)
    # IPv6 addresses don't suit a regex, so try each word.
    for word in command.replace(",", " ").split():
        if word.count(":") >= 2:
            try:
                found.append(str(ipaddress.ip_network(word.strip("[]'\""), strict=False)))
            except ValueError:
                pass
    return found


def _tools_in(command: str) -> list:
    """The program each part of a pipeline runs, with its arguments."""
    parts = []
    for piece in re.split(r"\|\|?|&&?|;|\n|\$\(|`", command):
        try:
            words = shlex.split(piece)
        except ValueError:
            words = piece.split()
        while words:
            first = os.path.basename(words[0]).lower()
            if first in _WRAPPERS or "=" in first or first.startswith("-") or first[:1].isdigit():
                words = words[1:]
                continue
            parts.append((first, words[1:]))
            break
    return parts


def check_command(command: str, tool: str = "", target: str = "") -> GateDecision:
    """
    Gate a full command line, for callers that have text and not a Tool object.

    Every host the command names must be authorized, not just the one the
    caller declared. Commands that don't involve a security tool (`ls`, `git
    clone`) only get the dangerous-pattern check, so the shell stays usable.

    This stops mistakes. It is not a sandbox: someone who hides a tool in a
    script or variable on their own machine can still get around it.
    """
    declared = (tool or "").lower()
    if declared == "shell":
        declared = ""
    programs = _tools_in(command)
    names    = {name for name, _ in programs} | ({declared} if declared else set())
    aimed    = names & NETWORK_TOOLS or (declared and declared not in LOCAL_INPUT_TOOLS)
    label    = declared or next(iter(sorted(names & NETWORK_TOOLS)), "shell")

    if not aimed:
        return check_tool_execution(label, "", command)

    # `nmap --version` and `nmap -h` touch nothing.
    if programs and all(args in (["-h"], ["--help"], ["--version"], ["-V"]) for _, args in programs):
        return check_tool_execution(label, "", command)

    targets = ([target] if target and target.strip() else []) + find_targets(command)
    if not targets and names & NETWORK_TOOLS:
        return GateDecision(
            allowed=False, source="unknown_target",
            reason=(f"❌ Can't tell what '{label}' is aimed at, so it was not run.\n"
                    "Use an IP address, a full hostname or a URL as the target."),
        )
    decision = check_tool_execution(label, "", command)
    for item in targets:
        if not decision.allowed:
            break
        decision = check_tool_execution(label, item, command)
    return decision


# ── Test helpers ─────────────────────────────────────────────────────────

def _reset_for_testing():
    """Clear the singleton state. Used by tests; not for production callers."""
    global _auth_manager, _guardrails, _lab_banner_shown
    with _auth_lock:
        _auth_manager = None
        _guardrails = None
        _lab_banner_shown = False
