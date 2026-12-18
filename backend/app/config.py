"""Runtime configuration for the AI layer.

Secrets are read from the process environment only. Nothing in this module (or
anywhere else) writes the Groq key to the database, the audit log, an HTTP
response, or the browser.

The default backend is ``offline`` so a fresh checkout runs with no key and no
network. ``groq`` turns on the hosted agents; every safety check stays local.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse


def _load_dotenv() -> None:
    """Populate ``os.environ`` from the repo-root ``.env`` if present.

    Existing process environment variables win (``setdefault``), so shell
    exports and pytest fixtures (which set ``SENTINEL_LLM_BACKEND=offline``)
    still take precedence.
    """
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


_load_dotenv()

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
OLLAMA_URL = "http://localhost:11434/api/chat"


def database_url() -> str:
    """Return the configured PostgreSQL connection URL.

    Normalizes ``postgres://`` (used by some managed hosts including Render)
    to ``postgresql://`` for Psycopg 3 and SQLAlchemy compatibility, and
    ensures ``sslmode=require`` for external Render PostgreSQL hosts when no
    explicit ``sslmode`` parameter is provided.
    """
    raw = (os.environ.get("DATABASE_URL") or "").strip()
    # Guard against accidentally double-pasted URLs in hosting dashboards
    for marker in ("postgresql://", "postgres://"):
        dup_idx = raw.find(marker, 14)
        if dup_idx != -1:
            raw = raw[:dup_idx].strip()
            break
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    if raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        query = parse_qs(parsed.query, keep_blank_values=True)
        if host.endswith(".render.com") and "sslmode" not in query:
            sep = "&" if parsed.query else ""
            new_query = f"{parsed.query}{sep}sslmode=require"
            raw = urlunparse(parsed._replace(query=new_query))
    return raw


def db_pool_min() -> int:
    return max(1, int(os.environ.get("SENTINEL_DB_POOL_MIN", "1")))


def db_pool_max() -> int:
    return max(db_pool_min(), int(os.environ.get("SENTINEL_DB_POOL_MAX", "10")))


def backend() -> str:
    return (os.environ.get("SENTINEL_LLM_BACKEND") or "offline").strip().lower()


def api_key() -> str:
    return (os.environ.get("GROQ_API_KEY") or "").strip()


def fast_model() -> str:
    return os.environ.get("GROQ_MODEL_FAST") or "openai/gpt-oss-20b"


def reasoning_model() -> str:
    return os.environ.get("GROQ_MODEL_REASONING") or "openai/gpt-oss-120b"


def ollama_model() -> str:
    return os.environ.get("SENTINEL_OLLAMA_MODEL") or "qwen2.5:7b"


def groq_configured() -> bool:
    return backend() == "groq" and bool(api_key())


def demo_mode() -> bool:
    """Demo mode is the default; it enables the simulator and demo panels."""
    return (os.environ.get("SENTINEL_DEMO_MODE") or "true").strip().lower() not in ("0", "false", "no")


# Conservative free-tier plan. Enforced in code, not in documentation.
GROQ_RPM = 30
GROQ_RPD = 1000
GROQ_TPM = int(os.environ.get("SENTINEL_GROQ_TPM", "30000"))
GROQ_TPD = 200_000
RPM_HEADROOM = 2          # stay under 30 requests / minute
DAILY_HEADROOM = 50       # stop at 950 requests / day

# Per-agent output budgets (tokens). Inputs are compact summaries, not raw rows.
BUDGET_TRIAGE = 1200
BUDGET_INVESTIGATOR = 3500
BUDGET_PLANNER = 2500
BUDGET_CRITIC = 1500
BUDGET_WHATIF = 900
BUDGET_QUERY = 700
BUDGET_RISK = 500
RUN_TOKEN_BUDGET = 8000
