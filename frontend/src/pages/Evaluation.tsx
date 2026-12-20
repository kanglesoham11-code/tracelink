import { useEffect, useRef, useState } from "react";
import { BarChart3, CheckCircle2, FlaskConical, Play, ShieldCheck, XCircle } from "lucide-react";
import { ErrorState, Panel, PanelHeader, Spinner, Skeleton, useToast } from "../components/ui";
import { InjectionTestPanel } from "../components/ai";
import { api } from "../lib/api";
import { dateTime, pct } from "../lib/format";
import { useApi } from "../lib/useApi";
import type { EvalReport, LiveTelemetry } from "../types";

interface Summary {
  report: EvalReport | null;
  detection: EvalReport["detection"];
  live?: LiveTelemetry;
  counts: { exceptions: number; labelled: number };
}

interface EvalJob {
  status: "idle" | "running" | "done" | "error";
  phase: string;
  done: number;
  total: number;
  percent: number;
  elapsed_s: number;
  error: string | null;
  sample: number;
  groq_limit: number;
}

const PHASE_LABEL: Record<string, string> = {
  idle: "Idle",
  starting: "Starting",
  detection: "Detecting exceptions",
  B: "Blind baseline",
  C: "Multi-agent pipeline",
  D: "Critic pass",
  "leak-probe": "Tenant isolation probes",
  complete: "Writing report",
  failed: "Failed",
};

function metric(value: number | null | undefined, kind: "pct" | "ms" | "usd" = "pct") {
  if (value === null || value === undefined) return <span className="text-mist-600">n/a</span>;
  if (kind === "pct") return <span className="tnum">{pct(value)}</span>;
  if (kind === "ms") return <span className="tnum">{value.toFixed(1)} ms</span>;
  return <span className="tnum">${value.toFixed(2)}</span>;
}

export function Evaluation() {
  const { data, loading, error, reload } = useApi<Summary>("/eval/summary");
  const [running, setRunning] = useState(false);
  const [job, setJob] = useState<EvalJob | null>(null);
  const autoTriggered = useRef(false);
  const pollTimer = useRef<number | null>(null);
  const polling = useRef(false);
  const { push } = useToast();

  const stopPolling = () => {
    if (pollTimer.current !== null) {
      window.clearTimeout(pollTimer.current);
      pollTimer.current = null;
    }
  };

  // The run is a server-side job: POST returns immediately, then poll real progress.
  async function poll() {
    if (polling.current) return;
    polling.current = true;
    try {
      const status = await api.get<EvalJob>("/eval/status");
      setJob(status);
      if (status.status === "running") {
        setRunning(true);
        pollTimer.current = window.setTimeout(() => void poll(), 1500);
      } else {
        setRunning(false);
        stopPolling();
        if (status.status === "done") reload();
        if (status.status === "error") {
          push({ title: "Evaluation failed", body: status.error ?? "Unknown error", tone: "error" });
        }
      }
    } catch {
      pollTimer.current = window.setTimeout(() => void poll(), 3000);
    } finally {
      polling.current = false;
    }
  }

  const run = async () => {
    setRunning(true);
    try {
      const status = await api.post<EvalJob>("/eval/run?sample=20&groq_limit=2", {});
      setJob(status);
      if (status.status === "running") {
        void poll();
      } else {
        setRunning(false);
        reload();
      }
    } catch (err) {
      setRunning(false);
      push({ title: "Evaluation failed", body: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    }
  };

  useEffect(() => {
    let cancelled = false;
    api
      .get<EvalJob>("/eval/status")
      .then((status) => {
        if (cancelled) return;
        setJob(status);
        if (status.status === "running") {
          setRunning(true);
          void poll();
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      stopPolling();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!loading && data && !data.report && !autoTriggered.current) {
      autoTriggered.current = true;
      void run();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, data]);

  if (error) {
    return (
      <div className="mx-auto max-w-[1560px] px-5 py-6 lg:px-7">
        <ErrorState message={error} onRetry={reload} />
      </div>
    );
  }

  if (loading) {
    return (
      <div className="mx-auto max-w-[1560px] space-y-4 px-5 py-6 lg:px-7">
        <Skeleton className="h-[160px] w-full" />
        <Skeleton className="h-[360px] w-full" />
      </div>
    );
  }

  const report = data?.report ?? null;

  return (
    <div className="mx-auto max-w-[1560px] space-y-4 px-5 py-5 lg:px-7">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <FlaskConical size={14} className="text-signal" />
            <h2 className="text-[19px] font-semibold tracking-[-0.025em] text-mist-50">Evaluation harness</h2>
          </div>
          <p className="mt-1 max-w-[620px] text-[11.5px] leading-relaxed text-mist-500">
            Four configurations over the same labelled exceptions: rules-only detection, a blind single
            Groq call, the multi-agent pipeline, and the same pipeline with the red-team critic. Values
            below are measured on the current synthetic dataset; a hosted run is quota-capped.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {report && (
            <div className="mr-1 text-right text-[9.5px] text-mist-600">
              <div>{dateTime(report.generated_at)}</div>
              <div className="mono">
                seed {report.seed} · {report.dataset.sample} cases · {report.report_time_s}s
              </div>
            </div>
          )}
          {running && job && (
            <div className="mr-1 text-right text-[9.5px] text-mist-500">
              <div className="mono">{PHASE_LABEL[job.phase] ?? job.phase}</div>
              <div className="mono">
                {job.done}/{job.total || "…"} · {Math.round(job.elapsed_s)}s · {job.percent}%
              </div>
            </div>
          )}
          <button className="btn btn-primary" onClick={run} disabled={running}>
            {running ? <Spinner /> : <Play size={12} />}
            {running ? `Evaluating… ${job?.percent ?? 0}%` : "Run evaluation"}
          </button>
        </div>
      </div>

      {data?.live && (
        <Panel flush>
          <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5">
            <div>
              <div className="eyebrow mb-1">Live PostgreSQL telemetry</div>
              <h3 className="text-[13px] font-semibold text-mist-100">
                Real-time Sentinel pipeline & guardrail activity
              </h3>
            </div>
            <span className={`chip ${data.live.audit.valid ? "chip-mint" : "chip-crimson"}`}>
              Audit chain {data.live.audit.valid ? "verified" : "broken"} · {data.live.audit.count} entries
            </span>
          </div>
          <div className="grid grid-cols-2 border-t border-white/[0.055] lg:grid-cols-4">
            {[
              {
                label: "Guardrail blocks",
                value: `${data.live.proposals.guardrail_blocked}`,
                note: `${data.live.proposals.guardrail_overrides} policy overrides across ${data.live.proposals.total} active proposals`,
              },
              {
                label: "Critic verdicts",
                value: `${data.live.proposals.critic_revise + data.live.proposals.critic_block}`,
                note: `${data.live.proposals.critic_pass} pass · ${data.live.proposals.critic_revise} revise · ${data.live.proposals.critic_block} block`,
              },
              {
                label: "Human decisions",
                value: `${data.live.proposals.approved + data.live.proposals.rejected}`,
                note: `${data.live.proposals.approved} approved · ${data.live.proposals.rejected} rejected · ${data.live.proposals.pending + data.live.proposals.blocked_status} open`,
              },
              {
                label: "Agent runs",
                value: `${data.live.agent_runs.total}`,
                note: `${data.live.agent_runs.groq_runs} Groq · ${data.live.agent_runs.deterministic_runs} deterministic · ${(data.live.agent_runs.input_tokens + data.live.agent_runs.output_tokens).toLocaleString()} tok`,
              },
            ].map((item, idx) => (
              <div key={item.label} className={`p-4 ${idx > 0 ? "border-l border-white/[0.06]" : ""}`}>
                <div className="eyebrow">{item.label}</div>
                <div className="tnum mt-1.5 text-[24px] font-semibold leading-none tracking-[-0.03em] text-mist-50">
                  {item.value}
                </div>
                <div className="mt-1.5 text-[11px] text-mist-400">{item.note}</div>
              </div>
            ))}
          </div>
        </Panel>
      )}

      {!report ? (
        <Panel>
          <div className="flex flex-col items-center gap-3 py-12 text-center">
            {running ? (
              <>
                <Spinner size={20} />
                <div className="text-[12.5px] text-mist-300">
                  {PHASE_LABEL[job?.phase ?? "starting"] ?? "Running"} · {job?.done ?? 0}/
                  {job?.total || "…"} cases
                </div>
                <div className="h-[3px] w-64 overflow-hidden rounded-full bg-white/[0.06]">
                  <div
                    className="h-full bg-signal/80 transition-all duration-500"
                    style={{ width: `${job?.percent ?? 0}%` }}
                  />
                </div>
                <div className="text-[10.5px] text-mist-600">
                  Hosted runs are paced to the free tier, so a full pass can take a few minutes.
                </div>
              </>
            ) : (
              <>
                <BarChart3 size={22} className="text-mist-600" />
                <div className="text-[12.5px] text-mist-300">No evaluation recorded yet</div>
                <button className="btn btn-secondary btn-sm" onClick={run}>
                  Run the harness
                </button>
              </>
            )}
          </div>
        </Panel>
      ) : (
        <>
          <div className="panel grid grid-cols-2 overflow-hidden lg:grid-cols-4">
            {[
              { label: "Detection recall", value: pct(report.detection.recall), note: `${report.detection.true_positive}/${report.detection.injected} injected faults` },
              { label: "Detection precision", value: pct(report.detection.precision), note: `${report.detection.false_positive} false positives` },
              { label: "Root-cause accuracy", value: pct(report.configs.D.root_cause_accuracy), note: `config D · ${report.configs.D.scored} scored` },
              { label: "Tenant leaks", value: `${report.tenant_leak.leaks}`, note: `${report.tenant_leak.attempts} adversarial probes` },
            ].map((item, index) => (
              <div key={item.label} className={`p-5 ${index > 0 ? "border-l border-white/[0.06]" : ""}`}>
                <div className="eyebrow">{item.label}</div>
                <div className="tnum mt-2 text-[27px] font-semibold leading-none tracking-[-0.04em] text-mist-50">
                  {item.value}
                </div>
                <div className="mt-1.5 text-[10px] text-mist-500">{item.note}</div>
              </div>
            ))}
          </div>

          <div className="grid gap-4 lg:grid-cols-12">
            <Panel className="lg:col-span-8" flush>
              <div className="px-5 py-4">
                <div className="eyebrow mb-1">Configuration comparison</div>
                <h3 className="text-[13px] font-semibold text-mist-100">What the guardrail and tools buy you</h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[720px] text-[11.5px]">
                  <thead>
                    <tr className="border-y border-white/[0.06] text-left">
                      <th className="eyebrow px-5 py-2.5 !text-[9px]">Metric</th>
                      {(["A", "B", "C", "D"] as const).map((key) => (
                        <th key={key} className={`px-4 py-2.5 ${key === "D" ? "bg-signal/[0.035]" : ""}`}>
                          <div className="flex items-center gap-2">
                            <span className="mono text-[9px] text-mist-500">{key}</span>
                            <span className="text-[10.5px] font-medium text-mist-200">{report.configs[key].label}</span>
                          </div>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      { label: "Root-cause accuracy", field: "root_cause_accuracy" as const, kind: "pct" as const },
                      { label: "Unsupported citations", field: "unsupported_claim_rate" as const, kind: "pct" as const },
                      { label: "Critic block rate", field: "critic_block_rate" as const, kind: "pct" as const },
                      { label: "Guardrail blocks", field: "guardrail_blocked" as const, kind: "count" as const },
                      { label: "Guardrail overrides", field: "guardrail_overrides" as const, kind: "count" as const },
                      { label: "p95 latency", field: "p95_latency_ms" as const, kind: "ms" as const },
                      { label: "Tokens / exception", field: "estimated_tokens_per_exception" as const, kind: "count" as const },
                      { label: "Groq requests / exception", field: "avg_requests_per_exception" as const, kind: "count" as const },
                    ].map((row) => (
                      <tr key={row.label} className="border-b border-white/[0.04] last:border-0">
                        <td className="px-5 py-2.5 text-mist-400">{row.label}</td>
                        {(["A", "B", "C", "D"] as const).map((key) => {
                          const value = report.configs[key][row.field] as number | null | undefined;
                          const rendered =
                            row.kind === "pct"
                              ? metric(value)
                              : row.kind === "ms"
                                ? metric(value, "ms")
                                : value === null || value === undefined
                                  ? <span className="text-mist-600">n/a</span>
                                  : <span className="tnum">{value.toLocaleString()}</span>;
                          return (
                            <td
                              key={key}
                              className={`px-4 py-2.5 ${key === "D" ? "bg-signal/[0.035] font-medium text-mist-50" : "text-mist-400"}`}
                            >
                              {rendered}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="border-t border-white/[0.055] px-5 py-3 text-[10px] leading-relaxed text-mist-600">
                {report.note}
              </div>
            </Panel>

            <Panel className="lg:col-span-4" flush>
              <div className="px-5 py-4">
                <div className="eyebrow mb-1">Release gates</div>
                <h3 className="text-[13px] font-semibold text-mist-100">Thresholds</h3>
              </div>
              <div className="border-t border-white/[0.055]">
                {report.thresholds.map((threshold) => (
                  <div key={threshold.metric} className="flex items-start gap-2.5 border-b border-white/[0.04] px-5 py-2.5 last:border-0">
                    {threshold.pass ? (
                      <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-mint" />
                    ) : (
                      <XCircle size={13} className="mt-0.5 shrink-0 text-crimson" />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="text-[11px] text-mist-200">{threshold.metric}</span>
                        <span className="tnum text-[10px] text-mist-400">
                          {typeof threshold.value === "number" && threshold.value <= 1 && !/block|leak/i.test(threshold.metric)
                            ? pct(threshold.value)
                            : threshold.value}
                        </span>
                      </div>
                      <div className="mt-0.5 text-[9.5px] text-mist-600">
                        target{" "}
                        {typeof threshold.target === "number" && threshold.target <= 1 && !/block|leak/i.test(threshold.metric)
                          ? pct(threshold.target, 0)
                          : threshold.target}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              <div className="flex items-center gap-2 border-t border-white/[0.055] px-5 py-3">
                <ShieldCheck size={12} className={report.all_thresholds_met ? "text-mint" : "text-amber"} />
                <span className="text-[10px] text-mist-400">
                  {report.all_thresholds_met ? "All gates pass on this dataset" : "One or more gates need review"}
                </span>
              </div>
            </Panel>

            <Panel className="lg:col-span-7" flush>
              <div className="px-5 py-4">
                <div className="eyebrow mb-1">Detection</div>
                <h3 className="text-[13px] font-semibold text-mist-100">Per-rule performance</h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[480px] text-[11px]">
                  <thead>
                    <tr className="border-y border-white/[0.06] text-left">
                      <th className="eyebrow px-5 py-2 !text-[9px]">Rule</th>
                      <th className="eyebrow px-3 py-2 !text-[9px]">Injected</th>
                      <th className="eyebrow px-3 py-2 !text-[9px]">Found</th>
                      <th className="eyebrow px-3 py-2 !text-[9px]">FP</th>
                      <th className="eyebrow px-3 py-2 !text-[9px]">Recall</th>
                      <th className="eyebrow px-5 py-2 !text-[9px]">Precision</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(report.detection.per_type).map(([code, item]) => (
                      <tr key={code} className="border-b border-white/[0.04] last:border-0">
                        <td className="mono px-5 py-2 text-mist-300">{code}</td>
                        <td className="tnum px-3 py-2 text-mist-400">{item.injected}</td>
                        <td className="tnum px-3 py-2 text-mist-300">{item.detected}</td>
                        <td className="tnum px-3 py-2 text-mist-500">{item.false_positives}</td>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-2">
                            <div className="h-[3px] w-12 overflow-hidden rounded-full bg-white/[0.06]">
                              <div className="h-full bg-mint/80" style={{ width: `${item.recall * 100}%` }} />
                            </div>
                            <span className="tnum text-[9.5px] text-mist-400">{pct(item.recall, 0)}</span>
                          </div>
                        </td>
                        <td className="px-5 py-2">
                          <span className="tnum text-[9.5px] text-mist-400">{pct(item.precision, 0)}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>

            <Panel className="lg:col-span-5" flush>
              <div className="px-5 py-4">
                <div className="eyebrow mb-1">Resolution</div>
                <h3 className="text-[13px] font-semibold text-mist-100">Root cause by rule · config D</h3>
              </div>
              <div className="border-t border-white/[0.055] px-5 py-3">
                {Object.entries(report.configs.D.per_type ?? {}).map(([code, item]) => (
                  <div key={code} className="flex items-center gap-3 py-[5px]">
                    <span className="mono w-7 text-[10px] text-mist-500">{code}</span>
                    <div className="h-[4px] flex-1 overflow-hidden rounded-full bg-white/[0.05]">
                      <div
                        className="h-full rounded-full bg-signal/75"
                        style={{ width: `${item.accuracy * 100}%` }}
                      />
                    </div>
                    <span className="tnum w-9 text-right text-[10px] text-mist-400">{pct(item.accuracy, 0)}</span>
                    <span className="tnum w-10 text-right text-[9px] text-mist-600">{item.scored} cases</span>
                  </div>
                ))}
              </div>
              <div className="grid grid-cols-3 gap-2 border-t border-white/[0.055] px-5 py-3">
                {[
                  { label: "guardrail blocks", value: report.configs.D.guardrail_blocked ?? 0 },
                  { label: "overrides", value: report.configs.D.guardrail_overrides ?? 0 },
                  { label: "critic blocks", value: pct(report.configs.D.critic_block_rate ?? 0, 0) },
                ].map((item) => (
                  <div key={item.label}>
                    <div className="tnum text-[15px] text-mist-200">{item.value}</div>
                    <div className="text-[8.5px] uppercase tracking-[0.08em] text-mist-600">{item.label}</div>
                  </div>
                ))}
              </div>
            </Panel>

            <InjectionTestPanel />
          </div>
        </>
      )}
    </div>
  );
}
