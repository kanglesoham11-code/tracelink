"""Compatibility shim for the model gateway.

The implementation moved to :mod:`app.agents.llm_client` when the multi-agent
layer was added. Old imports keep working, and the behaviour they expect —
``available``, ``backend``, ``model``, ``label``, ``complete_json`` — is
preserved by the new client.
"""

from .agents.llm_client import (  # noqa: F401
    CallMeta,
    JsonResult,
    LLMClient,
    LLMError,
    LLMRateLimited,
    LLMUnavailable,
)
