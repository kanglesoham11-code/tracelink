"""Compatibility shim: the guardrail now lives with the agents.

Kept so existing imports (``from app.guardrail import enforce``) and third-party
code continue to resolve. The implementation is still pure deterministic Python.
"""

from .agents.guardrail import (  # noqa: F401
    ALLOWED_ACTIONS,
    INJECTION_PATTERNS,
    SECRET_PATTERNS,
    SEVERITY_RANK,
    SUSPECT_TYPES,
    check_evidence,
    enforce,
    scan_injection,
    scan_secrets,
)
