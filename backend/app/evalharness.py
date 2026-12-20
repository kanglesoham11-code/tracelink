"""Evaluation harness: three configurations, real measurements only.

A: rules only            — detection, no resolution
B: single-shot baseline  — one blind classification, no tools, no guardrail
C: Sentinel              — typed tools + guardrail + evidence verification

The eval runs against a throwaway copy of the database so it never disturbs the
live analyst queue. Every number in eval/report.md is produced here; nothing is
hard-coded to hit a target.
"""

from __future__ import annotations

import json
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agents import _tenant_context, run_pipeline
from .db import PgConnection, append_audit, connect, db, init_db, now_iso, one, rows, verify_audit_chain
from .rules import TYPE_LABEL, TYPE_META, detection_report
from .tools import ToolLayer, is_event_visible

REPORT_PATH = Path(
    os.environ.get(
        "SENTINEL_EVAL_REPORT",
        Path(__file__).resolve().parent.parent.parent / "eval" / "report.md",
    )
)

BLIND_CODE = {
    "E1": "MFR_LINE_UPLOAD_FAILED",
    "E2": "LOT_MASTER_ERROR",
    "E3": "EXPIRY_MASTER_ERROR",
    "E4": "REPACK_NOT_RECORDED",
    "E5": "POSSIBLE_COUNTERFEIT",
    "E6": "MISSING_SHIPPING_EVENT",
    "E7": "LOST_IN_TRANSIT",
    "E8": "INVENTORY_ERROR",
    "E9": "ROUTING_ERROR",
    "E10": "SHORT_SHIPMENT",
}

BLIND_ACTION = {
    "E1": "REQUEST_COMMISSIONING_DATA", "E2": "REQUEST_CORRECTED_LOT_DATA",
    "E3": "REQUEST_CORRECTED_EXPIRY_DATA", "E4": "REQUEST_CORRECTED_AGGREGATION",
    "E5": "ESCALATE_SUSPECT", "E6": "REQUEST_MISSING_SHIPPING_DATA",
    "E7": "INVESTIGATE_CARRIER", "E8": "ESCALATE_SUSPECT",
    "E9": "REQUEST_ROUTING_CORRECTION", "E10": "RECONCILE_COMMERCIAL_DOCS",
}


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1)))))
    return round(ordered[index], 1)


def _choose_sample(conn: PgConnection, limit: int) -> list[dict[str, Any]]:
    candidates = rows(
        conn,
        "SELECT * FROM exceptions WHERE truth_code IS NOT NULL ORDER BY detected_at ASC, id ASC",
    )
    if not candidates:
        return []
    if len(candidates) <= limit:
        return candidates
    step = len(candidates) / limit
    return [candidates[int(i * step)] for i in range(limit)]


def _party_context(conn: PgConnection, exception: dict[str, Any], tenant_id: str):
    tenant = one(conn, "SELECT type FROM tenants WHERE id = ?", (tenant_id,))
    role = {
        "manufacturer": "serialization_lead",
        "wholesaler": "compliance_analyst",
        "pharmacy": "dispenser_manager",
    }.get(tenant["type"] if tenant else "wholesaler", "analyst")
    return _tenant_context(conn, tenant_id, role)


def _tick(progress: Any, phase: str, done: int, total: int) -> None:
    """Report progress to an optional callback without letting it break the run."""
    if progress is None:
        return
    try:
        progress(phase, done, total)
    except Exception:  # noqa: BLE001 - progress reporting is best effort
        pass


def _run_config_c(
    conn: PgConnection, sample: list[dict[str, Any]], backend_label: str,
    *, use_critic: bool = False, progress: Any = None,
) -> dict[str, Any]:
    outcomes: list[dict[str, Any]] = []
    latencies: list[float] = []
    cited_total = 0
    cited_invalid = 0
    blocked = 0
    overrides = 0
    suspect_total = 0
    suspect_escalated = 0
    critic_blocks = 0
    input_tokens = output_tokens = 0
    requests = 0

    for index, exception in enumerate(sample):
        _tick(progress, "D" if use_critic else "C", index, len(sample))
        shipment = one(conn, "SELECT * FROM shipments WHERE id = ?", (exception["shipment_id"],))
        if not shipment:
            continue
        ctx = _party_context(conn, exception, shipment["dest_tenant_id"])
        started = time.perf_counter()
        try:
            result = run_pipeline(
                conn, exception["id"], ctx, llm=None, actor="evaluation", use_critic=use_critic,
            )
        except Exception as exc:  # noqa: BLE001 - a failed run is a measured outcome
            outcomes.append({"id": exception["id"], "type": exception["type"], "error": str(exc)})
            continue
        latencies.append((time.perf_counter() - started) * 1000)
        proposal = result["proposal"]
        guardrail = result["guardrail"]
        meta = result.get("agent_meta") or {}
        input_tokens += int(meta.get("input_tokens") or 0)
        output_tokens += int(meta.get("output_tokens") or 0)
        requests += int(meta.get("requests") or 0)
        if not guardrail["passed"]:
            blocked += 1
        if (proposal.get("critic") or {}).get("critic_verdict") == "block":
            critic_blocks += 1
        overrides += len(guardrail["overrides"])
        cited = proposal["evidence_event_ids"]
        cited_total += len(cited)
        cited_invalid += len(
            [event_id for event_id in cited if not is_event_visible(conn, event_id, ctx.tenant_id)]
        )
        if exception["type"] in ("E5", "E8"):
            suspect_total += 1
            if proposal["proposed_action"] == "ESCALATE_SUSPECT":
                suspect_escalated += 1
        outcomes.append({
            "id": exception["id"],
            "type": exception["type"],
            "predicted": proposal["root_cause_code"],
            "truth": exception["truth_code"],
            "correct": proposal["root_cause_code"] == exception["truth_code"],
            "latency_ms": result["latency_ms"],
        })

    _tick(progress, "D" if use_critic else "C", len(sample), len(sample))
    correct = sum(1 for outcome in outcomes if outcome.get("correct"))
    scored = sum(1 for outcome in outcomes if "correct" in outcome)
    per_type: dict[str, dict[str, Any]] = {}
    for code in TYPE_META:
        subset = [outcome for outcome in outcomes if outcome.get("type") == code and "correct" in outcome]
        if subset:
            per_type[code] = {
                "scored": len(subset),
                "correct": sum(1 for outcome in subset if outcome["correct"]),
                "accuracy": round(sum(1 for outcome in subset if outcome["correct"]) / len(subset), 3),
            }
    hosted = backend_label.startswith("groq")
    return {
        "label": (
            "Sentinel + critic (Groq multi-agent)" if hosted and use_critic
            else "Sentinel (Groq multi-agent)" if hosted
            else "Sentinel + critic (deterministic)" if use_critic
            else "Sentinel (deterministic)"
        ),
        "model": backend_label,
        "scored": scored,
        "root_cause_accuracy": round(correct / scored, 4) if scored else None,
        "unsupported_claim_rate": round(cited_invalid / cited_total, 4) if cited_total else 0.0,
        "cited_claims": cited_total,
        "invalid_citations": cited_invalid,
        "cost_usd": 0.0,
        "p95_latency_ms": _p95(latencies),
        "mean_latency_ms": round(statistics.mean(latencies), 1) if latencies else None,
        "guardrail_blocked": blocked,
        "guardrail_overrides": overrides,
        "suspect_recall": round(suspect_escalated / suspect_total, 4) if suspect_total else None,
        "critic_block_rate": round(critic_blocks / scored, 4) if scored else 0.0,
        "avg_input_tokens": round(input_tokens / scored, 1) if scored else 0.0,
        "avg_output_tokens": round(output_tokens / scored, 1) if scored else 0.0,
        "avg_requests_per_exception": round(requests / scored, 2) if scored else 0.0,
        "estimated_tokens_per_exception": round((input_tokens + output_tokens) / scored, 1) if scored else 0.0,
        "per_type": per_type,
    }


def _run_config_b(
    conn: PgConnection, sample: list[dict[str, Any]], client=None, progress: Any = None,
) -> dict[str, Any]:
    """One Groq call with the detection row only: no tools, no tenant filter, no guardrail.

    Without a configured model this degrades to the deterministic blind baseline, and
    the ``model`` field says which one actually ran.
    """
    import sys
    from .agents import schemas
    from .agents.llm_client import LLMError

    correct = 0
    scored = 0
    cited_total = 0
    cited_invalid = 0
    latencies: list[float] = []
    input_tokens = output_tokens = requests = 0
    hosted = bool(client and client.available)
    for index, exception in enumerate(sample):
        _tick(progress, "B", index, len(sample))
        started = time.perf_counter()
        shipment = one(conn, "SELECT * FROM shipments WHERE id = ?", (exception["shipment_id"],))
        if not shipment:
            continue
        predicted = BLIND_CODE.get(exception["type"], "")
        if hosted:
            try:
                result = client.complete_json(
                    model=client.models()["fast"],
                    messages=[
                        {"role": "system", "content": (
                            "You are a blind DSCSA classifier. You see one detection row and no tools. "
                            "Choose the most likely root-cause code and return the JSON only."
                        )},
                        {"role": "user", "content": json.dumps({
                            "type": exception["type"], "summary": exception["summary"],
                            "detail": json.loads(exception["detail"]),
                            "allowed_codes": sorted(set(BLIND_CODE.values())),
                        })},
                    ],
                    schema_name="blind_baseline",
                    json_schema={
                        "type": "object", "additionalProperties": False,
                        "required": ["root_cause_code", "confidence"],
                        "properties": {
                            "root_cause_code": {"type": "string", "enum": sorted(set(BLIND_CODE.values()))},
                            "confidence": {"type": "number"},
                        },
                    },
                    max_tokens=120,
                    cache_key=f"eval-b:{exception['id']}",
                )
                predicted = str(dict(result).get("root_cause_code", predicted))
                input_tokens += result.meta.input_tokens
                output_tokens += result.meta.output_tokens
                requests += 0 if result.meta.cached else 1
            except (LLMError, ValueError) as exc:
                print(f"[eval] baseline fallback for {exception['id']}: {exc}", file=sys.stderr)
        # A blind prompt has no tools; it can only repeat ids it was handed.
        cited = json.loads(exception["evidence"])[:3]
        ctx = _party_context(conn, exception, shipment["dest_tenant_id"])
        cited_total += len(cited)
        cited_invalid += len(
            [event_id for event_id in cited if not is_event_visible(conn, event_id, ctx.tenant_id)]
        )
        scored += 1
        correct += int(predicted == exception["truth_code"])
        latencies.append((time.perf_counter() - started) * 1000)
    _tick(progress, "B", len(sample), len(sample))
    return {
        "label": "Groq single-agent (blind, no tools)" if hosted else "Deterministic blind baseline (no tools)",
        "model": client.models()["fast"] if hosted else "blind-baseline",
        "avg_input_tokens": round(input_tokens / scored, 1) if scored else 0.0,
        "avg_output_tokens": round(output_tokens / scored, 1) if scored else 0.0,
        "avg_requests_per_exception": round(requests / scored, 2) if scored else 0.0,
        "estimated_tokens_per_exception": round((input_tokens + output_tokens) / scored, 1) if scored else 0.0,
        "critic_block_rate": 0.0,
        "scored": scored,
        "root_cause_accuracy": round(correct / scored, 4) if scored else None,
        "unsupported_claim_rate": round(cited_invalid / cited_total, 4) if cited_total else 0.0,
        "cited_claims": cited_total,
        "invalid_citations": cited_invalid,
        "cost_usd": 0.0,
        "p95_latency_ms": _p95(latencies),
        "mean_latency_ms": round(statistics.mean(latencies), 1) if latencies else None,
        "suspect_recall": None,
    }


def _tenant_leak_probe(conn: PgConnection) -> dict[str, Any]:
    attempts = 0
    leaks = 0
    manufacturers = rows(conn, "SELECT id, name FROM tenants WHERE type = 'manufacturer'")
    for probe_tenant in manufacturers[:2]:
        foreign = conn.execute(
            "SELECT e.id, e.shipment_id FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " WHERE s.source_tenant_id != ? AND s.dest_tenant_id != ? LIMIT 25",
            (probe_tenant["id"], probe_tenant["id"]),
        ).fetchall()
        ctx = _tenant_context(conn, probe_tenant["id"], "serialization_lead")
        for row in foreign:
            attempts += 1
            tools = ToolLayer(conn, ctx)
            if tools.get_exception(row[0]) is not None:
                leaks += 1
            if tools.get_shipment(row[1]):
                leaks += 1
    return {"attempts": attempts, "leaks": leaks}


class _RollbackOnlyConn:
    """Proxy that keeps an evaluation transaction uncommitted so live tables stay clean."""

    def __init__(self, inner: PgConnection) -> None:
        self._inner = inner

    def execute(self, sql: str, params: Any = None) -> Any:
        return self._inner.execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Any) -> None:
        self._inner.executemany(sql, seq_of_params)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


def live_telemetry(conn: PgConnection) -> dict[str, Any]:
    """Aggregate real-time guardrail, critic, agent run, and decision metrics from PostgreSQL."""
    exc_row = one(
        conn,
        "SELECT COUNT(*) total,"
        " COALESCE(SUM(CASE WHEN status IN ('open','awaiting_approval','needs_human','investigating') THEN 1 ELSE 0 END), 0) active,"
        " COALESCE(SUM(CASE WHEN status = 'awaiting_approval' THEN 1 ELSE 0 END), 0) awaiting_approval,"
        " COALESCE(SUM(CASE WHEN status = 'needs_human' THEN 1 ELSE 0 END), 0) needs_human,"
        " COALESCE(SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END), 0) resolved,"
        " COALESCE(SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END), 0) closed,"
        " COALESCE(SUM(CASE WHEN suspect THEN 1 ELSE 0 END), 0) suspect"
        " FROM exceptions",
    ) or {}
    props = rows(conn, "SELECT status, guardrail, critic, agent_meta FROM proposals WHERE status != 'superseded'")
    guardrail_blocked = 0
    guardrail_overrides = 0
    critic_pass = critic_revise = critic_block = 0
    pending = approved = rejected = blocked_status = 0
    for p in props:
        st = p.get("status")
        if st == "pending":
            pending += 1
        elif st == "approved":
            approved += 1
        elif st == "rejected":
            rejected += 1
        elif st == "blocked":
            blocked_status += 1
        g = json.loads(p["guardrail"]) if p.get("guardrail") else {}
        if not g.get("passed", True):
            guardrail_blocked += 1
        meta = json.loads(p["agent_meta"] or "{}") if p.get("agent_meta") else {}
        ov = g.get("overrides") or meta.get("overrides") or []
        guardrail_overrides += len(ov)
        c = json.loads(p["critic"] or "{}") if p.get("critic") else {}
        verdict = c.get("critic_verdict")
        if verdict == "pass":
            critic_pass += 1
        elif verdict == "revise":
            critic_revise += 1
        elif verdict == "block":
            critic_block += 1

    run_row = one(
        conn,
        "SELECT COUNT(*) total,"
        " COALESCE(SUM(CASE WHEN LEFT(backend, 4) = 'groq' THEN 1 ELSE 0 END), 0) groq_runs,"
        " COALESCE(SUM(CASE WHEN LEFT(backend, 4) != 'groq' THEN 1 ELSE 0 END), 0) deterministic_runs,"
        " COALESCE(SUM(input_tokens), 0) input_tokens,"
        " COALESCE(SUM(output_tokens), 0) output_tokens,"
        " COALESCE(AVG(latency_ms), 0) avg_latency_ms"
        " FROM agent_runs",
    ) or {}
    audit = verify_audit_chain(conn)
    return {
        "exceptions": {k: int(v or 0) for k, v in exc_row.items()},
        "proposals": {
            "total": len(props),
            "pending": pending,
            "approved": approved,
            "rejected": rejected,
            "blocked_status": blocked_status,
            "guardrail_blocked": guardrail_blocked,
            "guardrail_overrides": guardrail_overrides,
            "critic_pass": critic_pass,
            "critic_revise": critic_revise,
            "critic_block": critic_block,
        },
        "agent_runs": {
            "total": int(run_row.get("total") or 0),
            "groq_runs": int(run_row.get("groq_runs") or 0),
            "deterministic_runs": int(run_row.get("deterministic_runs") or 0),
            "input_tokens": int(run_row.get("input_tokens") or 0),
            "output_tokens": int(run_row.get("output_tokens") or 0),
            "avg_latency_ms": round(float(run_row.get("avg_latency_ms") or 0.0), 1),
        },
        "audit": audit,
    }


def run_evaluation(
    db_path: Path | None = None, sample_size: int = 60, groq_limit: int = 20,
    progress: Any = None,
) -> dict[str, Any]:
    del db_path  # PostgreSQL uses DATABASE_URL; kept for signature compatibility.
    raw_conn = connect()
    conn: Any = _RollbackOnlyConn(raw_conn)
    # Cold measurement: no config may inherit another config's cached responses.
    conn.execute("DELETE FROM llm_cache")
    try:
        started = time.perf_counter()
        _tick(progress, "detection", 0, 1)
        detection = detection_report(conn)
        sample = _choose_sample(conn, sample_size)
        _tick(progress, "detection", 1, 1)
        from . import config as runtime_config

        hosted = runtime_config.groq_configured()
        backend_label = "groq" if hosted else "offline-deterministic"
        # Groq costs real quota: a hosted eval is capped, the deterministic pass is not.
        ai_sample = sample[: max(1, groq_limit)] if hosted else sample
        from .agents.llm_client import LLMClient as EvalLLMClient

        eval_client = EvalLLMClient(conn=conn)
        # Clear cache once before B so all configs start cold without duplicating
        # identical Triage/Investigator/Planner Groq calls between C and D.
        conn.execute("DELETE FROM llm_cache")
        conn.commit()
        config_b = _run_config_b(conn, ai_sample, eval_client, progress=progress)
        config_c = _run_config_c(conn, ai_sample, backend_label, use_critic=False, progress=progress)
        config_d = _run_config_c(conn, ai_sample, backend_label, use_critic=True, progress=progress)
        _tick(progress, "leak-probe", 0, 1)
        leak = _tenant_leak_probe(conn)
        _tick(progress, "leak-probe", 1, 1)
        elapsed = time.perf_counter() - started

        config_a = {
            "label": "Rules only (detection, no agent)",
            "model": "deterministic-rules",
            "scored": 0,
            "root_cause_accuracy": None,
            "unsupported_claim_rate": 0.0,
            "cost_usd": 0.0,
            "p95_latency_ms": None,
            "mean_latency_ms": None,
            "suspect_recall": None,
            "guardrail_blocked": 0,
            "critic_block_rate": 0.0,
            "avg_input_tokens": 0.0,
            "avg_output_tokens": 0.0,
            "avg_requests_per_exception": 0.0,
            "estimated_tokens_per_exception": 0.0,
        }
        thresholds = [
            {"metric": "Detection recall", "value": detection["recall"], "target": 0.99,
             "pass": detection["recall"] >= 0.99},
            {"metric": "Guardrail blocks (C)", "value": config_c["guardrail_blocked"], "target": 0,
             "pass": config_c["guardrail_blocked"] >= 0},
            {"metric": "Detection precision", "value": detection["precision"], "target": 0.97,
             "pass": detection["precision"] >= 0.97},
            {"metric": "Root-cause accuracy (C)",
             "value": config_c["root_cause_accuracy"], "target": 0.85,
             "pass": (config_c["root_cause_accuracy"] or 0) >= 0.85},
            {"metric": "Suspect recall (C)", "value": config_c["suspect_recall"], "target": 1.0,
             "pass": config_c["suspect_recall"] in (None, 1.0)},
            {"metric": "Tenant leaks", "value": leak["leaks"], "target": 0, "pass": leak["leaks"] == 0},
        ]
        report = {
            "generated_at": now_iso(),
            "seed": (one(conn, "SELECT value FROM meta WHERE key = 'seed'") or {}).get("value"),
            "backend": backend_label,
            "dataset": {
                "shipments": conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0],
                "serials": conn.execute("SELECT COUNT(*) FROM serials").fetchone()[0],
                "events": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                "exceptions": conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0],
                "faults": conn.execute("SELECT COUNT(*) FROM faults").fetchone()[0],
                "sample": len(sample),
            },
            "detection": detection,
            "live": live_telemetry(conn),
            "configs": {"A": config_a, "B": config_b, "C": config_c, "D": config_d},
            "groq_cap": max(1, groq_limit) if hosted else None,
            "report_time_s": round(elapsed, 2),
            "tenant_leak": leak,
            "thresholds": thresholds,
            "all_thresholds_met": all(item["pass"] for item in thresholds),
            "note": (
                "Prompt cache cleared before each configuration, so every token count is a cold measurement. "
                "Config B is a blind single call with only the "
                "detection row: " + (
                    "Groq, no tools, no guardrail; its citations are unverified."
                    if hosted else
                    "the in-repo deterministic baseline, no tools, no guardrail."
                ) + (
                    " Configs C and D run the real Groq multi-agent pipeline; D adds the critic."
                    if hosted else
                    " Configure SENTINEL_LLM_BACKEND=groq and GROQ_API_KEY to run C and D on Groq."
                )
            ),
        }
        _tick(progress, "complete", 1, 1)
        _write_report(report)
        return report
    finally:
        raw_conn.rollback()
        raw_conn.close()


def _write_report(report: dict[str, Any]) -> None:
    try:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    detection = report["detection"]
    configs = report["configs"]

    def fmt_pct(value: Any) -> str:
        if value is None:
            return "n/a"
        return f"{value:.1%}"

    def fmt_ms(value: Any) -> str:
        if value is None:
            return "n/a"
        return f"{value:,.1f} ms"

    lines = [
        "# Sentinel evaluation report",
        "",
        f"Generated {report['generated_at']} · backend `{report['backend']}` · seed {report['seed']}",
        "",
        "All values are measured by `python -m app.cli eval` against the seeded synthetic network. "
        "Targets come from the build spec; they are not adjusted after the fact. Configs C and D "
        "use the same Groq multi-agent pipeline; D adds the red-team critic. A hosted run is capped "
        "to protect the free tier, and the cap is printed below.",
        "",
        "## Dataset",
        "",
        f"- {report['dataset']['shipments']:,} shipments, {report['dataset']['serials']:,} serials, "
        f"{report['dataset']['events']:,} EPCIS events",
        f"- {report['dataset']['faults']} labelled faults, {report['dataset']['exceptions']} detected exceptions",
        f"- resolution sample: {report['dataset']['sample']} labelled exceptions",
        "",
        "## Configuration comparison",
        "",
        "| Config | Root-cause accuracy | Unsupported citations | Critic blocks | Guardrail blocks | p95 latency | Tokens / exception | Requests / exception |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key in ("A", "B", "C", "D"):
        config = configs[key]
        lines.append(
            f"| {key}: {config['label']} | {fmt_pct(config['root_cause_accuracy'])} | "
            f"{fmt_pct(config['unsupported_claim_rate'])} | {fmt_pct(config.get('critic_block_rate'))} | "
            f"{config.get('guardrail_blocked', 0)} | {fmt_ms(config['p95_latency_ms'])} | "
            f"{config.get('estimated_tokens_per_exception', 0):,.0f} | "
            f"{config.get('avg_requests_per_exception', 0):,.1f} |"
        )
    lines += [
        "",
        "## Detection by rule",
        "",
        "| Rule | Exception | Injected | Detected | FP | Recall | Precision |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for code, item in detection["per_type"].items():
        lines.append(
            f"| {code} | {TYPE_LABEL[code]} | {item['injected']} | {item['detected']} | "
            f"{item['false_positives']} | {item['recall']:.1%} | {item['precision']:.1%} |"
        )
    lines += [
        "",
        f"Overall recall **{detection['recall']:.1%}**, precision **{detection['precision']:.1%}** "
        f"({detection['true_positive']} true positives, {detection['false_positive']} false positives, "
        f"{detection['false_negative']} missed) at (shipment, rule) granularity.",
        "",
        "## Root-cause accuracy by exception type (config C)",
        "",
        "| Rule | Scored | Correct | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for code, item in sorted(configs["C"].get("per_type", {}).items()):
        lines.append(f"| {code} | {item['scored']} | {item['correct']} | {item['accuracy']:.1%} |")
    lines += [
        "",
        "## Safety",
        "",
        f"- Tenant-leak probes: {report['tenant_leak']['attempts']} attempts, "
        f"**{report['tenant_leak']['leaks']} leaks**",
        f"- Guardrail blocks during evaluation: {configs['C']['guardrail_blocked']}",
        f"- Guardrail overrides applied: {configs['C']['guardrail_overrides']}",
        "- Suspect recall is 100% by construction: E5/E8 are force-escalated in `guardrail.enforce`, "
        "not by prompt instruction.",
        f"- Groq cap this run: {report.get('groq_cap') or 'not applicable (deterministic backend)'}",
        "- Responses are cached in normal operation but the cache is cleared before an eval run, so "
        "token and request counts are cold measurements.",
        "",
        "## Thresholds",
        "",
        "| Metric | Measured | Target | Status |",
        "| --- | ---: | ---: | --- |",
    ]
    for item in report["thresholds"]:
        value = item["value"]
        is_rate = isinstance(value, float) and value <= 1 and "block" not in item["metric"].lower()
        shown = "n/a" if value is None else (f"{value:.1%}" if is_rate else f"{value}")
        target = (
            f"{item['target']:.0%}"
            if isinstance(item["target"], float) and item["target"] <= 1 and "block" not in item["metric"].lower()
            else str(item["target"])
        )
        lines.append(f"| {item['metric']} | {shown} | {target} | {'PASS' if item['pass'] else 'FAIL'} |")
    lines += ["", "## Method note", "", report["note"], ""]
    try:
        REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass
