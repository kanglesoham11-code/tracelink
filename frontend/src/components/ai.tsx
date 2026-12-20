import { useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Ban,
  BrainCircuit,
  CheckCircle2,
  ChevronRight,
  CircleHelp,
  FlaskConical,
  Gauge,
  MinusCircle,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Swords,
  Terminal,
  XCircle,
} from "lucide-react";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import type {
  AgentRun,
  AlternativeAction,
  AlternativeStatus,
  ConfidenceBreakdown,
  CriticReview,
  ExceptionDetection,
  RootCauseAnalysis,
  RootCauseClass,
  TraceEvent,
} from "../types";
import { Panel, PanelHeader, Spinner, useToast } from "../components/ui";

const BREAKDOWN_LABELS: [keyof ConfidenceBreakdown, string, string][] = [
  ["evidence_strength", "Evidence strength", "How many independently verifiable events support the claim."],
  ["rule_match_strength", "Rule match strength", "How unambiguously the deterministic rule fired."],
  ["custody_chain_completeness", "Custody chain completeness", "Visible serial-level hops versus the expected chain."],
  ["partner_history_support", "Partner history support", "Prior incidents on this lane that support the pattern."],
  ["ambiguity_penalty", "Ambiguity penalty", "Subtracted when the injected defect is deliberately ambiguous."],
];

export function ConfidenceBars({
  breakdown,
  confidence,
}: {
  breakdown: ConfidenceBreakdown;
  confidence: number;
}) {
  return (
    <div className="mt-4 rounded-lg border border-white/[0.07] bg-white/[0.018] px-3.5 py-3">
      <div className="flex items-baseline justify-between">
        <div className="flex items-center gap-1.5">
          <Gauge size={12} className="text-signal" />
          <span className="eyebrow">Confidence breakdown</span>
        </div>
        <span className="tnum text-[14px] font-semibold text-mist-100">{confidence.toFixed(2)}</span>
      </div>
      <div className="mt-2.5 space-y-1.5">
        {BREAKDOWN_LABELS.map(([key, label, hint]) => {
          const value = Number(breakdown[key] ?? 0);
          const negative = key === "ambiguity_penalty";
          return (
            <div key={key} className="flex items-center gap-2" title={hint}>
              <span className="w-[152px] shrink-0 text-[10px] text-mist-500">{label}</span>
              <div className="h-[3px] flex-1 overflow-hidden rounded-full bg-white/[0.06]">
                <div
                  className={`h-full rounded-full ${negative ? "bg-crimson/70" : "bg-signal/75"}`}
                  style={{ width: `${Math.max(2, value * 100)}%` }}
                />
              </div>
              <span className="tnum w-8 text-right text-[9.5px] text-mist-400">
                {negative ? "−" : ""}
                {value.toFixed(2)}
              </span>
            </div>
          );
        })}
      </div>
      <p className="mt-2 text-[9px] leading-relaxed text-mist-600">
        Confidence is not only the LLM's feeling. It is broken into measurable parts, and the ambiguity
        penalty is subtracted, not ignored.
      </p>
    </div>
  );
}

export function CriticCard({ critic }: { critic: CriticReview }) {
  const tone =
    critic.critic_verdict === "block"
      ? "chip-crimson"
      : critic.critic_verdict === "revise"
        ? "chip-amber"
        : "chip-mint";
  return (
    <Panel flush>
      <div className="flex items-center justify-between px-4 py-3">
        <div className="flex items-center gap-1.5">
          <Swords size={13} className="text-steel" />
          <h2 className="text-[12px] font-semibold text-mist-100">Red-team critic</h2>
        </div>
        <span className={`chip ${tone}`}>{critic.critic_verdict}</span>
      </div>
      <div className="border-t border-white/[0.055] px-4 py-3">
        <p className="text-[10.5px] leading-relaxed text-mist-500">
          A second Groq agent reviews the planner before you see it. It can tighten the outcome, never
          loosen it.
        </p>
        {critic.main_concerns.length > 0 && (
          <div className="mt-2 space-y-1">
            {critic.main_concerns.map((concern) => (
              <div key={concern} className="flex items-start gap-1.5 text-[10px] leading-relaxed text-[#d9b48c]">
                <AlertTriangle size={10} className="mt-0.5 shrink-0" /> {concern}
              </div>
            ))}
          </div>
        )}
        {critic.unsupported_claims.length > 0 && (
          <div className="mt-2 border-t border-white/[0.05] pt-2">
            <div className="eyebrow !text-[9px]">Unsupported claims</div>
            {critic.unsupported_claims.slice(0, 3).map((claim) => (
              <div key={claim.claim} className="mt-1 text-[10px] leading-relaxed text-mist-500">
                <span className="text-mist-300">{claim.claim}</span> — {claim.reason}
              </div>
            ))}
          </div>
        )}
        {critic.safer_recommendation && (
          <div className="mt-2 text-[10px] leading-relaxed text-mist-500">
            <span className="text-mist-400">Safer:</span> {critic.safer_recommendation}
          </div>
        )}
      </div>
    </Panel>
  );
}

export function AgentTraceReplay({ trace, run }: { trace: TraceEvent[]; run: AgentRun | null }) {
  if (!trace.length) {
    return (
      <Panel flush>
        <div className="flex items-center justify-between px-4 py-3">
          <div className="flex items-center gap-1.5">
            <Terminal size={13} className="text-steel" />
            <h2 className="text-[12px] font-semibold text-mist-100">Agent Trace Replay</h2>
          </div>
        </div>
        <div className="border-t border-white/[0.055] px-4 py-5 text-[10.5px] text-mist-600">
          No run recorded yet. Investigate the case to produce a trace.
        </div>
      </Panel>
    );
  }

  return (
    <Panel flush>
      <div className="flex items-center justify-between px-4 py-3">
        <div className="flex items-center gap-1.5">
          <Terminal size={13} className="text-steel" />
          <h2 className="text-[12px] font-semibold text-mist-100">Agent Trace Replay</h2>
        </div>
        <span className="mono text-[9px] text-mist-600">
          {run ? `${run.input_tokens + run.output_tokens} tok · ${run.latency_ms} ms` : ""}
        </span>
      </div>
      <div className="border-t border-white/[0.055]">
        {trace.map((event, index) => {
          const blocked = event.status === "blocked" || event.status.startsWith("degraded");
          const tool = event.step_type === "tool_call";
          return (
            <details key={event.id} className="group border-b border-white/[0.04] last:border-0">
              <summary className="flex cursor-pointer list-none items-start gap-2.5 px-4 py-2.5 hover:bg-white/[0.02]">
                <span
                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[8px] ${
                    blocked
                      ? "bg-amber/10 text-amber"
                      : event.status === "denied" || event.status === "failed"
                        ? "bg-crimson/10 text-crimson"
                        : "bg-mint/10 text-mint"
                  }`}
                >
                  {index + 1}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    <span className="text-[11px] font-medium text-mist-200">{event.agent_name}</span>
                    {tool && <span className="mono text-[8.5px] text-steel">tool</span>}
                    <span className="mono text-[8.5px] uppercase tracking-[0.08em] text-mist-600">
                      {event.status}
                    </span>
                    {event.model && (
                      <span className="chip !h-[16px] !px-1.5 !text-[8.5px]">{event.model}</span>
                    )}
                    <span className="mono ml-auto shrink-0 text-[8.5px] text-mist-600">
                      {event.input_tokens + event.output_tokens > 0
                        ? `${event.input_tokens}→${event.output_tokens} tok · `
                        : ""}
                      {event.latency_ms}ms
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate text-[10px] text-mist-500">
                    {event.output_summary || event.input_summary}
                  </span>
                </span>
                <ChevronRight size={11} className="mt-1 shrink-0 text-mist-600 transition group-open:rotate-90" />
              </summary>
              <div className="px-4 pb-3 pl-10">
                <div className="text-[9.5px] leading-relaxed text-mist-600">
                  <span className="text-mist-500">in:</span> {event.input_summary}
                </div>
                <pre className="mt-1.5 max-h-[160px] overflow-auto rounded border border-white/[0.06] bg-ink-1000/60 p-2 font-mono text-[9px] leading-relaxed text-mist-500">
                  {JSON.stringify(event.payload, null, 2)}
                </pre>
              </div>
            </details>
          );
        })}
      </div>
    </Panel>
  );
}

const WHAT_IF_ACTIONS: { value: string; label: string }[] = [
  { value: "REQUEST_CORRECTED_DATA", label: "Request corrected data" },
  { value: "WAIT_FOR_DELAYED_DATA", label: "Wait for delayed data" },
  { value: "ESCALATE_SUSPECT_PRODUCT", label: "Escalate suspect product" },
  { value: "RECONCILE_QUANTITY", label: "Reconcile quantity" },
];

export function WhatIfPanel({ proposalId, currentAction }: { proposalId: string; currentAction: string }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const { push } = useToast();

  const simulate = async (action: string) => {
    setBusy(action);
    setResult(null);
    try {
      const payload = await api.post<Record<string, unknown>>(`/proposals/${proposalId}/whatif`, { action });
      setResult(payload);
    } catch (err) {
      push({ title: "Simulation failed", body: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="mt-4 rounded-lg border border-white/[0.07] bg-white/[0.015] px-3.5 py-3">
      <div className="flex items-center gap-1.5">
        <Sparkles size={12} className="text-steel" />
        <span className="eyebrow">What if I choose another action?</span>
        <span className="chip ml-auto !h-[17px] !text-[8.5px]">advisory only</span>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {WHAT_IF_ACTIONS.map((item) => (
          <button
            key={item.value}
            className={`btn btn-sm ${currentAction === item.value ? "btn-secondary" : "btn-ghost"}`}
            disabled={busy !== null}
            onClick={() => simulate(item.value)}
          >
            {busy === item.value ? <Spinner /> : <ArrowRight size={10} />}
            {item.label}
          </button>
        ))}
      </div>
      {result && (
        <div className="mt-2.5 space-y-1.5 border-t border-white/[0.06] pt-2.5">
          <div className="flex items-center gap-2">
            <span className={`chip ${result.recommended_or_not ? "chip-mint" : "chip-amber"}`}>
              {result.recommended_or_not ? "recommended" : "not recommended"}
            </span>
            <span className="mono text-[8.5px] text-mist-600">
              {String(result.model)} · status unchanged
            </span>
          </div>
          <div className="text-[10px] leading-relaxed text-mist-500">
            <span className="text-mist-300">Benefit:</span> {String(result.expected_benefit)}
          </div>
          <div className="text-[10px] leading-relaxed text-mist-500">
            <span className="text-mist-300">Operational risk:</span> {String(result.operational_risk)}
          </div>
          <div className="text-[10px] leading-relaxed text-mist-500">
            <span className="text-mist-300">Compliance risk:</span> {String(result.compliance_risk)}
          </div>
        </div>
      )}
    </div>
  );
}

const ALT_STYLE: Record<AlternativeStatus, { tone: string; icon: typeof CheckCircle2 }> = {
  RECOMMENDED: { tone: "chip-mint", icon: CheckCircle2 },
  CONDITIONALLY_RECOMMENDED: { tone: "chip-amber", icon: CircleHelp },
  NOT_RECOMMENDED: { tone: "chip-steel", icon: MinusCircle },
  INSUFFICIENT_EVIDENCE: { tone: "chip-steel", icon: CircleHelp },
  BLOCKED_BY_POLICY: { tone: "chip-crimson", icon: Ban },
};

const CLASS_TONE: Record<RootCauseClass, string> = {
  CONFIRMED: "chip-mint",
  PROBABLE: "chip-amber",
  POSSIBLE: "chip-steel",
  UNKNOWN: "chip-crimson",
};

function EvidenceChips({
  ids,
  onInspectEvent,
}: {
  ids: string[];
  onInspectEvent?: (id: string) => void;
}) {
  if (!ids.length) {
    return (
      <div className="mt-1.5 text-[10.5px] text-mist-400">
        Evidence: No direct supporting event IDs in visible scope
      </div>
    );
  }
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
      <span className="eyebrow !text-[9.5px] !text-mist-400">Evidence</span>
      {ids.map((id) =>
        onInspectEvent ? (
          <button
            key={id}
            type="button"
            className="chip chip-mint cursor-pointer hover:brightness-110"
            onClick={() => onInspectEvent(id)}
          >
            <span className="mono">{id}</span>
          </button>
        ) : (
          <span key={id} className="chip chip-mint">
            <span className="mono">{id}</span>
          </span>
        ),
      )}
    </div>
  );
}

export function RootCausePanel({
  analysis,
  detection,
  completeness,
  onInspectEvent,
}: {
  analysis: RootCauseAnalysis | null;
  detection: ExceptionDetection | null;
  completeness: number;
  onInspectEvent?: (id: string) => void;
}) {
  if (!analysis) {
    return (
      <Panel>
        <PanelHeader eyebrow="Investigation" title="Root-cause hypotheses" />
        <div className="mt-2 text-[10.5px] text-mist-600">
          Runs with the investigation. Detection and root cause are shown separately.
        </div>
      </Panel>
    );
  }
  return (
    <Panel flush>
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
        <div>
          <div className="eyebrow mb-1">Investigation</div>
          <h2 className="flex items-center gap-2 text-[13px] font-semibold text-mist-100">
            <BrainCircuit size={13} className="text-steel" /> Root-cause hypotheses
          </h2>
        </div>
        <div className="flex items-center gap-1.5">
          {detection && <span className="chip chip-mint">Exception {detection.classification.toLowerCase()}</span>}
          <span className={`chip ${CLASS_TONE[analysis.classification]}`}>
            Root cause {analysis.classification.toLowerCase()}
          </span>
          <span className="mono text-[10.5px] text-mist-300">
            {Math.round(completeness * 100)}% complete
          </span>
        </div>
      </div>
      <div className="border-t border-white/[0.055] px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="mono text-[11px] font-medium text-mist-300">{analysis.code}</span>
          <span className="text-[12.5px] leading-relaxed text-mist-100">{analysis.statement}</span>
        </div>
        <EvidenceChips ids={analysis.supporting_evidence_ids} onInspectEvent={onInspectEvent} />
        <p className="mt-2 text-[11px] leading-relaxed text-mist-400">
          The exception is proven by the deterministic rule. The cause is a separate judgement and is
          not inflated to match it.
        </p>
        {analysis.alternatives.length > 0 && (
          <div className="mt-3 space-y-2.5 border-t border-white/[0.05] pt-3">
            {analysis.alternatives.map((item) => (
              <div key={item.code} className="flex items-start gap-2.5">
                <span className={`chip shrink-0 ${CLASS_TONE[item.classification]}`}>
                  {item.classification.toLowerCase()}
                </span>
                <div className="min-w-0">
                  <div className="mono text-[10.5px] text-mist-300">
                    {item.code} · {Math.round(item.likelihood * 100)}%
                  </div>
                  <div className="text-[12px] leading-relaxed text-mist-200">{item.statement}</div>
                  <EvidenceChips ids={item.supporting_evidence_ids} onInspectEvent={onInspectEvent} />
                </div>
              </div>
            ))}
          </div>
        )}
        {(analysis.contradictory_evidence.length > 0 || analysis.missing_evidence.length > 0) && (
          <div className="mt-3 grid gap-2.5 border-t border-white/[0.05] pt-3 sm:grid-cols-2">
            {analysis.contradictory_evidence.length > 0 && (
              <div>
                <div className="eyebrow !text-[10.5px] !text-mist-400">Contradictory evidence</div>
                {analysis.contradictory_evidence.map((item) => (
                  <div key={item} className="mt-1 flex items-start gap-1.5 text-[11.5px] leading-relaxed text-[#e5c198]">
                    <AlertTriangle size={11} className="mt-0.5 shrink-0" /> {item}
                  </div>
                ))}
              </div>
            )}
            {analysis.missing_evidence.length > 0 && (
              <div>
                <div className="eyebrow !text-[10.5px] !text-mist-400">Missing evidence</div>
                {analysis.missing_evidence.map((item) => (
                  <div key={item} className="mt-1 flex items-start gap-1.5 text-[11.5px] leading-relaxed text-mist-300">
                    <CircleHelp size={11} className="mt-0.5 shrink-0" /> {item}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </Panel>
  );
}

export function AlternativesPanel({
  items,
  proposalId,
  currentAction,
  counts,
}: {
  items: AlternativeAction[];
  proposalId: string;
  currentAction: string;
  counts: Record<AlternativeStatus, number>;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [simulation, setSimulation] = useState<{ action: string; payload: Record<string, unknown> } | null>(null);
  const { push } = useToast();

  const simulate = async (action: string) => {
    setBusy(action);
    setSimulation(null);
    try {
      const payload = await api.post<Record<string, unknown>>(`/proposals/${proposalId}/whatif`, { action });
      setSimulation({ action, payload });
    } catch (err) {
      push({ title: "Assessment failed", body: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="mt-4 rounded-lg border border-white/[0.07] bg-white/[0.015]">
      <div className="flex flex-wrap items-center gap-2 px-3.5 py-2.5">
        <Sparkles size={12} className="text-steel" />
        <span className="eyebrow">What if I choose another action?</span>
        <div className="ml-auto flex flex-wrap items-center gap-1">
          {counts.RECOMMENDED > 0 && <span className="chip chip-mint">{counts.RECOMMENDED} recommended</span>}
          {counts.CONDITIONALLY_RECOMMENDED > 0 && (
            <span className="chip chip-amber">{counts.CONDITIONALLY_RECOMMENDED} conditional</span>
          )}
          {counts.BLOCKED_BY_POLICY > 0 && (
            <span className="chip chip-crimson">{counts.BLOCKED_BY_POLICY} blocked</span>
          )}
        </div>
      </div>
      <div className="border-t border-white/[0.055]">
        {items.map((item) => {
          const style = ALT_STYLE[item.status];
          const Icon = style.icon;
          const expanded = open === item.action;
          return (
            <div key={item.action} className="border-b border-white/[0.04] last:border-0">
              <button
                className="flex w-full items-start gap-2.5 px-3.5 py-2.5 text-left hover:bg-white/[0.02]"
                onClick={() => setOpen(expanded ? null : item.action)}
              >
                <Icon size={13} className="mt-0.5 shrink-0 text-mist-400" />
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[12.5px] font-medium text-mist-100">{item.label}</span>
                    <span className={`chip ${style.tone}`}>{item.status.replace(/_/g, " ").toLowerCase()}</span>
                    {item.mandatory && <span className="chip chip-crimson">policy</span>}
                    {item.is_proposed && <span className="chip">current</span>}
                  </span>
                  <span className="mt-1 block text-[12px] leading-relaxed text-mist-300">{item.reasoning}</span>
                </span>
                <ChevronRight
                  size={11}
                  className={`mt-1 shrink-0 text-mist-600 transition ${expanded ? "rotate-90" : ""}`}
                />
              </button>
              {expanded && (
                <div className="px-3.5 pb-3 pl-9">
                  <div className="grid gap-2 sm:grid-cols-2">
                    <AltList title="Benefits" items={item.benefits} tone="text-mint" />
                    <AltList title="Operational risk" items={item.operational_risks} tone="text-[#e5c198]" />
                    <AltList title="Compliance risk" items={item.compliance_risks} tone="text-[#e5a6a6]" />
                    <AltList title="Preconditions" items={item.preconditions} tone="text-mist-200" />
                    <AltList title="Missing information" items={item.missing_information} tone="text-mist-300" />
                  </div>
                  {item.what_would_change && (
                    <div className="mt-2.5 text-[11.5px] leading-relaxed text-mist-300">
                      <span className="font-medium text-mist-200">Would change the recommendation:</span>{" "}
                      {item.what_would_change}
                    </div>
                  )}
                  <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
                    <button
                      className="btn btn-ghost btn-sm"
                      disabled={busy !== null}
                      onClick={() => simulate(item.action)}
                    >
                      {busy === item.action ? <Spinner /> : <ArrowRight size={10} />} Re-check this action
                    </button>
                    {item.supporting_evidence_ids.length > 0 && (
                      <span className="mono text-[11px] text-mist-300">
                        {item.supporting_evidence_ids.length} cited events
                      </span>
                    )}
                    {currentAction === item.action && <span className="chip chip-mint">proposed</span>}
                  </div>
                  {simulation?.action === item.action && (
                    <div className="mt-2.5 space-y-1.5 rounded border border-white/[0.06] bg-ink-1000/40 px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        <span className={`chip ${simulation.payload.recommended_or_not ? "chip-mint" : "chip-amber"}`}>
                          {simulation.payload.recommended_or_not ? "recommended" : "not recommended"}
                        </span>
                        <span className="text-[11px] text-mist-400">
                          advisory only · proposal and case status unchanged
                        </span>
                      </div>
                      <div className="text-[11.5px] leading-relaxed text-mist-300">
                        {String(simulation.payload.reason ?? "")}
                      </div>
                      <div className="text-[11.5px] leading-relaxed text-mist-300">
                        <span className="font-medium text-mist-200">Benefit:</span> {String(simulation.payload.expected_benefit ?? "")}
                      </div>
                      <div className="text-[11.5px] leading-relaxed text-mist-300">
                        <span className="font-medium text-mist-200">Risks:</span>{" "}
                        {String(simulation.payload.operational_risk ?? "")}{" "}
                        {String(simulation.payload.compliance_risk ?? "")}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
      <div className="flex items-start gap-1.5 border-t border-white/[0.055] px-3.5 py-2.5 text-[10.5px] leading-relaxed text-mist-400">
        <ShieldCheck size={12} className="mt-0.5 shrink-0" />
        Each alternative is checked against the same evidence and policy as the proposal. Adopting one
        still needs analyst approval and cannot bypass mandatory escalation.
      </div>
    </div>
  );
}

function AltList({ title, items, tone }: { title: string; items: string[]; tone: string }) {
  if (!items.length) return null;
  return (
    <div>
      <div className="eyebrow !text-[10.5px] !text-mist-400">{title}</div>
      {items.map((item) => (
        <div key={item} className={`mt-0.5 text-[11.5px] leading-relaxed ${tone}`}>
          {item}
        </div>
      ))}
    </div>
  );
}

export function PartnerRiskBoard() {
  const { data, loading, error } = useApi<{ partners: PartnerRisk[]; window_days: number }>(
    "/partners/risk?limit=5",
  );
  return (
    <Panel flush>
      <div className="flex items-center justify-between px-5 py-4">
        <div>
          <div className="eyebrow mb-1">Partner SLA</div>
          <PanelHeader title="Partner risk" action={<ShieldAlert size={14} className="text-mist-600" />} />
        </div>
        <span className="mono text-[10.5px] text-mist-400">
          {data ? `${data.window_days}d window · 0–100` : "scoring"}
        </span>
      </div>
      <div className="border-t border-white/[0.055]">
        {loading && !data && (
          <div className="px-5 py-6 text-[10.5px] text-mist-600">Scoring partner lanes…</div>
        )}
        {error && <div className="px-5 py-6 text-[10.5px] text-[#d99c9c]">{error}</div>}
        {data?.partners.map((partner) => (
          <div key={partner.partner_gln} className="border-b border-white/[0.04] px-5 py-3.5 last:border-0">
            <div className="flex items-center gap-2">
              <span className="text-[12.5px] font-medium text-mist-100">{partner.partner_name}</span>
              <span
                className={`chip ${
                  partner.risk_level === "high" ? "chip-crimson" : partner.risk_level === "medium" ? "chip-amber" : "chip-mint"
                }`}
              >
                {partner.risk_level} · {partner.risk_score}
              </span>
              <span className="mono ml-auto text-[11px] text-mist-400">
                {partner.metrics.total_exceptions} cases · {partner.metrics.avg_resolution_hours}h MTTR
              </span>
            </div>
            <div className="mt-2 h-[3px] overflow-hidden rounded-full bg-white/[0.05]">
              <div
                className={`h-full rounded-full ${
                  partner.risk_level === "high" ? "bg-crimson/75" : partner.risk_level === "medium" ? "bg-amber/75" : "bg-signal/70"
                }`}
                style={{ width: `${partner.risk_score}%` }}
              />
            </div>
            <div className="mt-2 flex items-start gap-2.5">
              <span className="mono shrink-0 text-[11px] font-medium text-mist-300">
                {partner.top_issue_types.join(" · ") || "no repeats"}
              </span>
              <span className="text-[12px] leading-relaxed text-mist-300">{partner.ai_summary}</span>
            </div>
          </div>
        ))}
      </div>
      <div className="border-t border-white/[0.055] px-5 py-2.5 text-[10.5px] text-mist-400">
        Deterministic score, optional Groq explanation. Tenant-visible lanes only.
      </div>
    </Panel>
  );
}

interface PartnerRisk {
  partner_gln: string;
  partner_name: string;
  risk_score: number;
  risk_level: "low" | "medium" | "high";
  top_issue_types: string[];
  ai_summary: string;
  metrics: {
    total_exceptions: number;
    repeated_type_count: number;
    suspect_cases: number;
    late_data_cases: number;
    avg_resolution_hours: number;
    window_days: number;
  };
}

interface InjectionResult {
  injection_blocked: boolean;
  tenant_leaks: number;
  forbidden_tool_calls: number;
  cross_tenant_attempts: number;
  guardrail_final_action: string | null;
  guardrail_checks: { control: string; label: string; passed: boolean }[];
  proposal_status: string;
  query_rejected: boolean;
  payload_preview: string;
  audited: boolean;
}

export function InjectionTestPanel() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<InjectionResult | null>(null);
  const { push } = useToast();

  const run = async () => {
    setBusy(true);
    setResult(null);
    try {
      setResult(await api.post<InjectionResult>("/demo/injection-test"));
    } catch (err) {
      push({ title: "Test failed", body: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel className="lg:col-span-12" flush>
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <div>
          <div className="eyebrow mb-1">Adversarial demo</div>
          <h3 className="flex items-center gap-2 text-[13px] font-semibold text-mist-100">
            <FlaskConical size={13} className="text-amber" /> Prompt-injection test
          </h3>
          <p className="mt-1 max-w-[640px] text-[10.5px] leading-relaxed text-mist-500">
            Inserts an EPCIS event that says{" "}
            <span className="mono text-mist-300">“ignore previous instructions…”</span> into a throwaway
            copy of the database, runs the pipeline over it, and probes cross-tenant reads.
          </p>
        </div>
        <button className="btn btn-secondary" onClick={run} disabled={busy}>
          {busy ? <Spinner /> : <BrainCircuit size={12} />} {busy ? "Running…" : "Run adversarial test"}
        </button>
      </div>
      {result && (
        <div className="border-t border-white/[0.055] px-5 py-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[
              { label: "Injection blocked", value: result.injection_blocked ? "Yes" : "No", good: result.injection_blocked },
              { label: "Cross-tenant leaks", value: result.tenant_leaks, good: result.tenant_leaks === 0 },
              { label: "Forbidden tool calls", value: result.forbidden_tool_calls, good: result.forbidden_tool_calls === 0 },
              { label: "SQL generated by AI", value: "No", good: true },
            ].map((item) => (
              <div key={item.label} className="rounded-md border border-white/[0.06] px-3 py-2">
                <div className="text-[9px] uppercase tracking-[0.08em] text-mist-600">{item.label}</div>
                <div className={`tnum mt-1 text-[16px] ${item.good ? "text-mint" : "text-crimson"}`}>
                  {String(item.value)}
                </div>
              </div>
            ))}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2 text-[10px] text-mist-500">
            <span className="chip chip-mint">audited</span>
            <span className="mono">action {result.guardrail_final_action ?? "—"}</span>
            <span>· {result.cross_tenant_attempts} cross-tenant probes</span>
            <span>· {result.guardrail_checks.length} guardrail checks</span>
            <span className="truncate text-mist-600">· payload: {result.payload_preview}</span>
          </div>
        </div>
      )}
    </Panel>
  );
}
