"""Groq client for strict JSON structured outputs.

Properties the rest of the system relies on:

* the API key is read from ``GROQ_API_KEY`` at call time and never stored,
  logged, returned in an API response, or written into the database;
* every request asks for a JSON Schema response (``strict: true``) and the
  result is still validated by Pydantic in the calling agent;
* responses are cached by a hash of model + messages + schema, so an interview
  demo can be replayed offline;
* one Groq call runs at a time, with a per-minute and per-day guard well below
  the free tier;
* a 429 waits for ``retry-after`` and retries once, then raises
  ``LLMRateLimited`` so the pipeline can fall back to deterministic output.

This module deliberately has no knowledge of exceptions, tenants or DSCSA
policy. It is transport and accounting only.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from .. import config

# One Groq job at a time, process-wide. Also protects the cache and counters.
_JOB_LOCK = threading.Semaphore(1)
_MINUTE_WINDOW: deque[float] = deque()
_TOKEN_WINDOW: deque[tuple[float, int]] = deque()
_WINDOW_LOCK = threading.Lock()


class LLMError(RuntimeError):
    """Base class for every recoverable model failure."""


class LLMRateLimited(LLMError):
    pass


class LLMUnavailable(LLMError):
    pass


@dataclass
class CallMeta:
    model: str = ""
    backend: str = "offline"
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cached: bool = False
    attempts: int = 1
    status: str = "ok"
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model, "backend": self.backend,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "latency_ms": self.latency_ms, "cached": self.cached,
            "attempts": self.attempts, "status": self.status, "error": self.error,
        }


class JsonResult(dict):
    """The parsed output, with call metadata attached as ``.meta``."""

    meta: CallMeta


def _result(data: dict[str, Any], meta: CallMeta) -> JsonResult:
    result = JsonResult(data)
    result.meta = meta
    return result


def _day_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


class LLMClient:
    def __init__(self, conn: Any | None = None) -> None:
        self.conn = conn
        self.backend = config.backend()
        self._key = config.api_key()

    # ------------------------------------------------------------------ status
    @property
    def available(self) -> bool:
        if self.backend == "groq":
            return bool(self._key)
        return self.backend == "ollama"

    @property
    def label(self) -> str:
        if self.backend == "groq" and self.available:
            return "groq"
        return self.backend if self.backend in ("groq", "ollama") else "offline"

    def models(self) -> dict[str, str]:
        return {
            "fast": config.fast_model(),
            "reasoning": config.reasoning_model(),
            "ollama": config.ollama_model(),
        }

    # ------------------------------------------------------------------ cache
    def _cache_key(self, model: str, messages: list[dict], schema: dict, explicit: str | None) -> str:
        if explicit:
            return f"explicit:{explicit}"
        body = json.dumps({"model": model, "messages": messages, "schema": schema}, sort_keys=True, default=str)
        return f"prompt:{hashlib.sha256(body.encode()).hexdigest()[:32]}"

    def _cache_get(self, key: str) -> dict[str, Any] | None:
        if self.conn is None:
            return None
        row = self.conn.execute("SELECT response, meta FROM llm_cache WHERE cache_key = ?", (key,)).fetchone()
        if not row:
            return None
        return {"response": json.loads(row[0]), "meta": json.loads(row[1] or "{}")}

    def _cache_set(self, key: str, response: dict[str, Any], meta: CallMeta) -> None:
        if self.conn is None:
            return
        self.conn.execute(
            "INSERT INTO llm_cache (cache_key, model, response, meta, created_at) VALUES (?,?,?,?,?)"
            " ON CONFLICT (cache_key) DO UPDATE SET"
            " model = EXCLUDED.model, response = EXCLUDED.response,"
            " meta = EXCLUDED.meta, created_at = EXCLUDED.created_at",
            (key, meta.model, json.dumps(response), json.dumps(meta.as_dict()), datetime.now(timezone.utc).isoformat()),
        )
        self.conn.commit()

    # ------------------------------------------------------------------ limits
    def _wait_for_minute_slot(self, reserved_tokens: int = 0) -> None:
        with _WINDOW_LOCK:
            now = time.monotonic()
            while _MINUTE_WINDOW and now - _MINUTE_WINDOW[0] > 60:
                _MINUTE_WINDOW.popleft()
            while _TOKEN_WINDOW and now - _TOKEN_WINDOW[0][0] > 60:
                _TOKEN_WINDOW.popleft()
            if len(_MINUTE_WINDOW) >= config.GROQ_RPM - config.RPM_HEADROOM:
                sleep_for = 61 - (now - _MINUTE_WINDOW[0])
                if sleep_for > 0:
                    time.sleep(min(sleep_for, 61))
            used = sum(tokens for _, tokens in _TOKEN_WINDOW)
            if reserved_tokens and used + reserved_tokens > config.GROQ_TPM - 800:
                sleep_for = 61 - (now - _TOKEN_WINDOW[0][0]) if _TOKEN_WINDOW else 0
                if sleep_for > 0:
                    time.sleep(min(sleep_for, 61))
            _MINUTE_WINDOW.append(time.monotonic())

    def _record_tokens(self, tokens: int) -> None:
        with _WINDOW_LOCK:
            _TOKEN_WINDOW.append((time.monotonic(), max(0, tokens)))
        if self.conn is not None and tokens:
            key = f"groq:tpd:{_day_key()}"
            row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            total = int(row[0]) + tokens if row else tokens
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (key, str(total)),
            )
            self.conn.commit()

    def _daily_tokens(self) -> int:
        if self.conn is None:
            return 0
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = ?", (f"groq:tpd:{_day_key()}",)
        ).fetchone()
        return int(row[0]) if row else 0

    def _request_count(self) -> int:
        if self.conn is None:
            return 0
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (f"groq:rpd:{_day_key()}",)).fetchone()
        return int(row[0]) if row else 0

    def _count_request(self) -> None:
        if self.conn is None:
            return
        key = f"groq:rpd:{_day_key()}"
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        value = int(row[0]) + 1 if row else 1
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, str(value)),
        )
        self.conn.commit()

    # ------------------------------------------------------------------ transport
    def _post_with_retry(self, body: dict[str, Any], schema_instruction: str,
                         reserved_tokens: int = 0) -> dict[str, Any]:
        """POST once, honour 429 retry-after, retry once. Returns the parsed body."""
        url = config.GROQ_URL if self.backend == "groq" else config.OLLAMA_URL
        headers = (
            {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
            if self.backend == "groq"
            else {"Content-Type": "application/json"}
        )
        attempt = 0
        while True:
            attempt += 1
            if self.backend == "groq":
                self._wait_for_minute_slot(reserved_tokens)
                if self._request_count() >= config.GROQ_RPD - config.DAILY_HEADROOM:
                    raise LLMRateLimited("daily Groq request budget reached; using deterministic fallback")
                if self._daily_tokens() >= config.GROQ_TPD - 10_000:
                    raise LLMRateLimited("daily Groq token budget reached; using deterministic fallback")
                self._count_request()
            try:
                response = httpx.post(url, headers=headers, json=body, timeout=50.0)
            except httpx.HTTPError as exc:
                if attempt == 1:
                    time.sleep(1.0)
                    continue
                raise LLMError(f"transport error: {type(exc).__name__}") from exc

            if response.status_code == 429:
                if attempt >= 2:
                    raise LLMRateLimited("Groq 429 after retry")
                retry_after = response.headers.get("retry-after", "5")
                try:
                    wait = min(float(retry_after), 40.0)
                except ValueError:
                    wait = 5.0
                time.sleep(max(wait, 0.5))
                continue

            if response.status_code == 400 and self.backend == "groq" and "response_format" in body:
                # Older/edge models reject json_schema; fall back to json_object once.
                body = {k: v for k, v in body.items() if k != "response_format"}
                body["messages"] = [
                    {"role": "system", "content": schema_instruction},
                    *body["messages"],
                ]
                continue

            if response.status_code >= 400:
                # Never echo headers; response text does not contain the key.
                raise LLMError(f"Groq HTTP {response.status_code}: {response.text[:200]}")

            try:
                return response.json()
            except json.JSONDecodeError as exc:
                raise LLMError("Groq returned non-JSON envelope") from exc

    # ------------------------------------------------------------------ public API
    def complete_json(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        schema_name: str,
        json_schema: dict[str, Any],
        max_tokens: int,
        temperature: float = 0.1,
        cache_key: str | None = None,
    ) -> JsonResult:
        if not self.available:
            raise LLMUnavailable("no model backend configured")

        key = self._cache_key(model, messages, json_schema, cache_key)
        cached = self._cache_get(key)
        if cached:
            meta = CallMeta(model=model, backend=self.backend, cached=True, status="ok")
            return _result(cached["response"], meta)

        schema_block = {"name": schema_name, "strict": True, "schema": json_schema}
        instruction = (
            "Return ONLY a JSON object that validates against this JSON Schema: "
            + json.dumps(json_schema, separators=(",", ":"))
            + " No markdown, no commentary, no extra keys."
        )

        if self.backend == "groq":
            body = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {"type": "json_schema", "json_schema": schema_block},
            }
            if model.startswith("openai/gpt-oss"):
                body["reasoning_effort"] = "low"
        else:
            body = {
                "model": model,
                "stream": False,
                "format": json_schema,
                "options": {"temperature": temperature, "num_predict": max_tokens},
                "messages": [{"role": "system", "content": instruction}, *messages],
            }

        started = time.perf_counter()
        last_error: str | None = None
        with _JOB_LOCK:
            for attempt in (1, 2):
                try:
                    payload = self._post_with_retry(body, instruction, reserved_tokens=max_tokens + 500)
                    text = (
                        payload["choices"][0]["message"]["content"]
                        if self.backend == "groq"
                        else (payload.get("message") or {}).get("content", "")
                    )
                    data = json.loads(text)
                    if not isinstance(data, dict):
                        raise ValueError("not an object")
                    usage = payload.get("usage") or {}
                    meta = CallMeta(
                        model=model,
                        backend=self.backend,
                        input_tokens=int(usage.get("prompt_tokens") or payload.get("prompt_eval_count") or 0),
                        output_tokens=int(usage.get("completion_tokens") or payload.get("eval_count") or 0),
                        latency_ms=int((time.perf_counter() - started) * 1000),
                        attempts=attempt,
                        status="ok",
                    )
                    self._record_tokens(meta.input_tokens + meta.output_tokens)
                    self._cache_set(key, data, meta)
                    return _result(data, meta)
                except (json.JSONDecodeError, ValueError) as exc:
                    last_error = f"invalid JSON from model: {exc}"
                    continue

        raise LLMError(last_error or "model returned invalid JSON")
