# ERR0RS-Ultimate Codebase Overview

## Architecture

ERR0RS-Ultimate is a Python security-operations and teaching platform with
multiple user interfaces and overlapping generations of core modules. At a
high level, commands enter through the CLI, dashboard, or API; routing,
agents, and workflows coordinate work; plugins and tool wrappers perform
operations; and shared context, authorization, AI, education, and reporting
support those flows.

```text
CLI / web dashboard / API
           ↓
command routing, agents, and YAML workflows
           ↓
plugins and tool wrappers ──→ authorization and execution
           ↕
shared session context + event bus
           ↕
LLM providers, local RAG, education, and reporting
```

### Key modules

| Area | Location | Responsibility |
|---|---|---|
| Application entry point | `main.py` | Boots CLI, dashboard, API, workflow, and report modes. |
| Shared runtime | `src/core/context.py` | Session state, targets, findings, permissions, action history, and event bus. |
| Plugin system | `src/core/plugin_base.py`, `src/core/plugin_manager.py`, `src/plugins/` | Defines plugin contracts, discovers manifest-based plugins, validates requests, and dispatches commands. |
| Routing and orchestration | `src/core/command_router.py`, `src/core/workflow/`, `src/orchestration/` | Resolves requests and coordinates workflows, campaigns, and execution modes. |
| Tool integrations | `src/core/tool_executor.py`, `src/core/base_tool.py`, `src/tools/` | Builds and runs tool commands, streams output, and parses results. |
| Safety controls | `src/security/` | Authorization, guardrails, and pre-execution checks. |
| AI and retrieval | `src/ai/` | LLM provider routing, agents, prompts, and RAG ingestion/retrieval. |
| Teaching and progression | `src/education/`, `src/education_new/`, `src/teach/`, `src/core/progression.py` | Lessons, operator coaching, and learning progress. |
| User interfaces | `src/ui/` | CLI, Flask/SocketIO dashboard, API routes, and static web UI. The application also has a FastAPI API path. |
| Reporting and data | `src/reporting/`, `src/core/db.py`, `src/core/mission_state.py` | Reports, database access, and mission state. |
| Extensible content | `src/tools/tool_registry*.json`, `workflows/`, `knowledge/` | Tool metadata, workflow definitions, and knowledge sources. |

### Tech stack

- **Language/runtime:** Python 3.10+; designed primarily for Kali/Parrot Linux
  and Raspberry Pi deployments.
- **Web/API:** Flask and Flask-SocketIO for the live dashboard; FastAPI and
  Pydantic for the API path.
- **AI and retrieval:** Ollama and LM Studio local inference, optional remote
  providers, ChromaDB, and sentence-transformers.
- **Persistence and events:** SQLite-oriented database modules, JSON-backed
  state, and an in-process event bus.
- **Frontend and operations:** HTML/JavaScript assets, YAML workflows,
  subprocess-based tool integrations, and hardware adapters.
- **Testing and tooling:** pytest, with Black, Ruff, and mypy configured in
  `pyproject.toml`.
