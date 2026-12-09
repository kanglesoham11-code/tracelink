"""Sentinel's agent layer.

Deterministic detection stays in :mod:`app.rules`; this package investigates,
explains, drafts and reviews. Human decisions live with the legacy workflow and
are re-exported here so existing imports keep working.
"""

from .legacy import (  # noqa: F401
    AgentError,
    _tenant_context,
    approve_proposal,
    edit_proposal,
    reject_proposal,
)
from .llm_client import LLMClient, LLMError, LLMRateLimited, LLMUnavailable  # noqa: F401
from .pipeline import run_pipeline  # noqa: F401
