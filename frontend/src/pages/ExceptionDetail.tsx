import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Boxes,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleDashed,
  Clock3,
  ExternalLink,
  FileJson2,
  GitBranch,
  Package,
  Play,
  ShieldAlert,
  ShieldCheck,
  X,
  XCircle,
} from "lucide-react";
import { ConfidenceRing, Countdown } from "../components/charts";
import { AgentTraceReplay, AlternativesPanel, ConfidenceBars, CriticCard, RootCausePanel } from "../components/ai";
import {
  CopyButton,
  EmptyState,
  ErrorState,
  Modal,
  Panel,
  PanelHeader,
  SeverityDot,
  Skeleton,
  Spinner,
  StatusPill,
  TypeChip,
  useToast,
} from "../components/ui";
import { api } from "../lib/api";
import { actionLabel, dateTime, relativeTime, shortDate, stepLabel } from "../lib/format";
import { useApi } from "../lib/useApi";
import type { AuditEntry, ExceptionDetail, GuardrailCheck } from "../types";

const ACTIONS = [
  "REQUEST_COMMISSIONING_DATA",
  "REQUEST_CORRECTED_LOT_DATA",
  "REQUEST_CORRECTED_EXPIRY_DATA",
  "REQUEST_CORRECTED_AGGREGATION",
  "REQUEST_MISSING_SHIPPING_DATA",
  "WAIT_FOR_TRANSMISSION",
  "INVESTIGATE_CARRIER",
  "ESCALATE_SUSPECT",
  "QUARANTINE_PRODUCT",
  "REQUEST_ROUTING_CORRECTION",
  "RECONCILE_COMMERCIAL_DOCS",
];

const STEP_COLOR: Record<string, string> = {
  commissioning: "#809399",
  packing: "#7fb6d9",
  shipping: "#f0b354",
  receiving: "#6fe3b4",
  decommissioning: "#ff6b6b",
  unpacking: "#809399",
};

export function ExceptionPage() {
  const { id } = useParams();
  const { data, loading, error, reload } = useApi<ExceptionDetail>(id ? `/exceptions/${id}` : null);
  const [decision, setDecision] = useState<null | "approve" | "edit" | "reject">(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [eventId, setEventId] = useState<string | null>(null);
  const [rawEvent, setRawEvent] = useState<Record<string, unknown> | null>(null);
  const { push } = useToast();
  const navigate = useNavigate();

  useEffect(() => {
    setRawEvent(null);
  }, [eventId]);

  useEffect(() => {
    if (!eventId) return;
    const load = async () => {
      try {
        const payload = await api.get<Record<string, unknown>>(`/events/${eventId}`);
        setRawEvent(payload);
      } catch (err) {
        push({ title: "Evidence unavailable", body: err instanceof Error ? err.message : "Access denied", tone: "error" });
        setEventId(null);
      }
    };
    void load();
  }, [eventId, push]);

  if (loading || !data) {
    if (error)
      return (
        <div className="mx-auto max-w-[1560px] px-5 py-6 lg:px-7">
          <ErrorState message={error} onRetry={reload} />
        </div>
      );
    return (
      <div className="mx-auto max-w-[1560px] space-y-4 px-5 py-6 lg:px-7">
        <Skeleton className="h-24 w-full" />
        <div className="grid gap-4 lg:grid-cols-12">
          <Skeleton className="h-[420px] lg:col-span-8" />
          <Skeleton className="h-[420px] lg:col-span-4" />
        </div>
      </div>
    );
  }

  const { exception, proposal } = data;
  const guardrail = proposal?.guardrail;
  const isPending = proposal?.status === "pending" || proposal?.status === "blocked";
  const manualReview = proposal?.status === "needs_human_manual_review";
  const line = data.commercial.line;
  const deadline = guardrail?.deadline ?? null;

  const act = async (kind: "approve" | "reject" | "edit", payload: Record<string, unknown>) => {
    if (!proposal) return;
    setBusy(kind);
    try {
      await api.post(`/proposals/${proposal.id}/${kind}`, payload);
      setDecision(null);
      push({
        title: kind === "reject" ? "Proposal rejected" : kind === "edit" ? "Edited and approved" : "Proposal approved",
        body: kind === "reject" ? "Case closed with your reason on record." : "Decision written to the audit chain.",
        tone: kind === "reject" ? "default" : "success",
      });
      reload();
    } catch (err) {
      push({ title: "Decision failed", body: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    } finally {
      setBusy(null);
    }
  };

  const investigate = async () => {
    setBusy("investigate");
    try {
      await api.post(`/exceptions/${exception.id}/investigate`, {});
      push({ title: "Investigation complete", body: "A fresh proposal was generated and guarded.", tone: "success" });
      reload();
    } catch (err) {
      push({ title: "Investigation failed", body: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="mx-auto max-w-[1560px] px-5 py-5 lg:px-7">
      <Link to="/queue" className="mb-4 inline-flex items-center gap-1.5 text-[10.5px] text-mist-500 transition hover:text-mist-200">
        <ArrowLeft size={11} /> Back to queue
      </Link>

      <div className="flex flex-col gap-5 border-b border-white/[0.06] pb-5 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="mono text-[10.5px] text-mist-500">{exception.id}</span>
            <TypeChip type={exception.type} name={exception.type_name} />
            <StatusPill status={exception.status} />
            <span className="flex items-center gap-1 text-[10px] capitalize text-mist-500">
              <SeverityDot severity={exception.severity} /> {exception.severity}
            </span>
            {exception.suspect && <span className="chip chip-crimson">suspect product</span>}
          </div>
          <h1 className="mt-2 max-w-[900px] text-[21px] font-semibold leading-[1.3] tracking-[-0.025em] text-mist-50">
            {exception.summary}
          </h1>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[10.5px] text-mist-500">
            <span className="flex items-center gap-1.5">
              <Package size={11} /> {exception.product?.name} · {exception.product?.ndc}
            </span>
            <span className="mono">{exception.shipment.id}</span>
            <span className="mono">PO {exception.shipment.po_number}</span>
            <span>detected {relativeTime(exception.detected_at)}</span>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <button className="btn btn-secondary" onClick={investigate} disabled={busy !== null}>
            {busy === "investigate" ? <Spinner /> : <Play size={12} />}
            Re-run investigation
          </button>
          {proposal && (isPending || manualReview) && (
            <>
              {!manualReview && (
                <button className="btn btn-secondary" onClick={() => setDecision("edit")}>
                  Edit
                </button>
              )}
              <button className="btn btn-danger" onClick={() => setDecision("reject")}>
                Reject
              </button>
              {!manualReview && (
                <button
                  className="btn btn-primary"
                  onClick={() => setDecision("approve")}
                  disabled={!proposal.guardrail.passed}
                  title={proposal.guardrail.passed ? "Approve the proposal" : "Guardrail blocked this proposal"}
                >
                  <Check size={13} /> Approve
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {exception.suspect && (
        <div className="mt-4 flex flex-col gap-3 rounded-lg border border-crimson/25 bg-crimson/[0.055] px-4 py-3 sm:flex-row sm:items-center">
          <div className="flex items-center gap-2">
            <ShieldAlert size={16} className="shrink-0 text-crimson" />
            <div>
              <div className="text-[12px] font-medium text-[#ffb3b3]">Suspect product investigation open</div>
              <div className="mt-0.5 text-[10.5px] leading-relaxed text-[#d99c9c]">
                DSCSA requires notification within 24 hours of determining a product is illegitimate. Escalation
                is forced by policy — the agent cannot downgrade it.
              </div>
            </div>
          </div>
          <div className="sm:ml-auto sm:text-right">
            <div className="eyebrow !text-[#d99c9c]">Notification clock</div>
            <div className="mt-1">
              <Countdown deadline={deadline} />
            </div>
          </div>
        </div>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-8">
          {/* PROPOSAL */}
          <Panel>
            <div className="flex items-start justify-between gap-4">
              <div>
                <div className="eyebrow mb-1.5">Agent resolution</div>
                <div className="flex items-center gap-2">
                  <h2 className="text-[14px] font-semibold tracking-[-0.015em] text-mist-50">
                    {proposal ? actionLabel(proposal.proposed_action) : "No proposal yet"}
                  </h2>
                  {proposal && <span className="chip">{proposal.root_cause_code}</span>}
                  {proposal && (
                    <span className={`chip ${proposal.guardrail.passed ? "chip-mint" : "chip-crimson"}`}>
                      {proposal.guardrail.passed ? "guardrail passed" : "blocked"}
                    </span>
                  )}
                </div>
              </div>
              {proposal && <ConfidenceRing value={proposal.confidence} />}
            </div>

            {!proposal ? (
              <EmptyState
                icon={<CircleDashed size={22} />}
                title="The agents have not run on this case"
                body="Run the investigation to walk the custody chain with tenant-scoped tools."
                action={
                  <button className="btn btn-primary btn-sm" onClick={investigate} disabled={busy !== null}>
                    <Play size={12} /> Run investigation
                  </button>
                }
              />
            ) : (
              <>
                <p className="mt-4 max-w-[760px] text-[12.5px] leading-[1.75] text-mist-200">{proposal.root_cause}</p>

                {proposal.confidence_breakdown && (
                  <ConfidenceBars
                    breakdown={proposal.confidence_breakdown}
                    confidence={proposal.confidence}
                  />
                )}

                <div className="mt-4">
                  <RootCausePanel
                    analysis={data.root_cause_analysis}
                    detection={data.exception_detection}
                    completeness={data.investigation_completeness}
                    onInspectEvent={setEventId}
                  />
                </div>

                <div className="mt-5 rounded-lg border border-white/[0.07] bg-white/[0.018]">
                  <div className="flex items-center justify-between border-b border-white/[0.06] px-3.5 py-2">
                    <span className="eyebrow">Draft partner message</span>
                    <div className="flex items-center gap-1">
                      <span className="mono text-[9px] text-mist-600">not sent</span>
                      <CopyButton value={proposal.draft_partner_message} label="Copy" />
                    </div>
                  </div>
                  <p className="whitespace-pre-wrap px-3.5 py-3 text-[12px] leading-[1.7] text-mist-300">
                    {proposal.draft_partner_message}
                  </p>
                </div>

                {proposal.draft_corrective_event && (
                  <details className="group mt-3 rounded-lg border border-white/[0.07]">
                    <summary className="flex cursor-pointer list-none items-center gap-2 px-3.5 py-2.5 text-[11px] text-mist-300 hover:text-mist-100">
                      <FileJson2 size={13} className="text-steel" />
                      Draft corrective EPCIS event
                      <span className="chip ml-1 !h-[18px] !text-[9px]">never committed</span>
                      <ChevronRight size={12} className="ml-auto transition group-open:rotate-90" />
                    </summary>
                    <div className="border-t border-white/[0.06]">
                      <div className="flex items-center justify-between px-3.5 py-1.5">
                        <span className="mono text-[9px] text-mist-600">EPCIS 2.0 · draft</span>
                        <CopyButton value={JSON.stringify(proposal.draft_corrective_event, null, 2)} />
                      </div>
                      <pre className="max-h-[300px] overflow-auto px-3.5 pb-3 font-mono text-[10.5px] leading-relaxed text-mist-400">
                        {JSON.stringify(proposal.draft_corrective_event, null, 2)}
                      </pre>
                    </div>
                  </details>
                )}

                {data.alternative_actions.length > 0 && (
                  <AlternativesPanel
                    items={data.alternative_actions}
                    proposalId={proposal.id}
                    currentAction={proposal.proposed_action}
                    counts={data.alternative_status_counts}
                  />
                )}

                {proposal.status !== "pending" && proposal.status !== "blocked" && (
                  <div className="mt-4 flex items-start gap-2.5 rounded-md border border-white/[0.07] bg-white/[0.02] px-3 py-2.5">
                    <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-mint" />
                    <div className="text-[11px] leading-relaxed text-mist-400">
                      <span className="font-medium capitalize text-mist-200">{proposal.status}</span> by{" "}
                      {proposal.decided_by ?? "analyst"} on {dateTime(proposal.decided_at)}.
                      {proposal.decision_note ? <span className="mt-1 block text-mist-500">“{proposal.decision_note}”</span> : null}
                    </div>
                  </div>
                )}
              </>
            )}
          </Panel>

          {/* EVIDENCE */}
          <Panel flush>
            <div className="flex items-center justify-between px-5 py-3.5">
              <div>
                <div className="eyebrow mb-1">Provenance</div>
                <h2 className="text-[13px] font-semibold text-mist-100">
                  Cited evidence
                  {proposal && (
                    <span className="ml-2 font-normal text-mist-500">
                      {proposal.evidence_event_ids.length} events
                    </span>
                  )}
                </h2>
              </div>
              <span className="chip chip-mint">
                <ShieldCheck size={10} /> verified
              </span>
            </div>
            <div className="border-t border-white/[0.055]">
              {data.evidence_events.length === 0 ? (
                <EmptyState title="No cited evidence" body="Evidence appears after the agent investigates the case." />
              ) : (
                data.evidence_events.map((event) => (
                  <button
                    key={event.id}
                    className="row-hover flex w-full items-center gap-3 border-b border-white/[0.04] px-5 py-2.5 text-left last:border-0"
                    onClick={() => setEventId(event.id)}
                  >
                    <span
                      className="h-1.5 w-1.5 shrink-0 rounded-full"
                      style={{ background: STEP_COLOR[event.step] ?? "#62757b" }}
                    />
                    <span className="mono w-[96px] shrink-0 text-[10px] text-mist-400">{event.id}</span>
                    <span className="chip !h-[19px] shrink-0">{stepLabel(event.step)}</span>
                    <span className="hidden min-w-0 flex-1 truncate text-[10.5px] text-mist-500 sm:block">
                      {event.tenant_name}
                    </span>
                    <span className="mono shrink-0 text-[9.5px] text-mist-600">{dateTime(event.event_time)}</span>
                    <FileJson2 size={12} className="ml-1 shrink-0 text-mist-600" />
                  </button>
                ))
              )}
            </div>
            <div className="flex items-center justify-between border-t border-white/[0.055] px-5 py-2.5 text-[10px] text-mist-600">
              <span>Every citation resolved against the caller's tenant scope.</span>
              <CopyButton value={JSON.stringify(proposal?.evidence_event_ids ?? [])} label="Copy ids" />
            </div>
          </Panel>

          {/* CUSTODY */}
          <Panel>
            <PanelHeader
              eyebrow="Custody graph"
              title={exception.subject.startsWith("urn:") ? "Serial movement" : "Shipment timeline"}
              action={<GitBranch size={14} className="text-mist-600" />}
            />
            <div className="mt-4">
              {data.custody_chain.length === 0 ? (
                <div className="text-[11.5px] text-mist-500">
                  No serial-level chain for this case. The shipment timeline below is the visible record.
                </div>
              ) : (
                <ol className="relative ml-1 border-l border-white/[0.09] pl-5">
                  {data.custody_chain.map((hop, index) => (
                    <li key={hop.event_id} className="relative pb-4 last:pb-0">
                      <span
                        className="absolute -left-[25px] top-1 h-2 w-2 rounded-full border-2 border-ink-900"
                        style={{ background: STEP_COLOR[hop.biz_step] ?? "#62757b" }}
                      />
                      <div className="flex flex-wrap items-baseline gap-x-2">
                        <span className="text-[11.5px] font-medium text-mist-200">{stepLabel(hop.biz_step)}</span>
                        <span className="mono text-[9.5px] text-mist-600">{hop.event_id}</span>
                        {hop.disposition && <span className="chip !h-[17px] !text-[9px]">{hop.disposition}</span>}
                      </div>
                      <div className="mt-0.5 text-[10.5px] text-mist-500">
                        {data.exception.source.id === hop.tenant_id
                          ? data.exception.source.name
                          : data.exception.destination.id === hop.tenant_id
                            ? data.exception.destination.name
                            : hop.tenant_id}{" "}
                        · <span className="mono text-mist-600">{hop.location}</span>
                      </div>
                      <div className="mono mt-0.5 text-[9px] text-mist-600">{dateTime(hop.event_time)}</div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </Panel>

          {/* AGGREGATION */}
          {data.aggregation.length > 0 && (
            <Panel flush>
              <div className="flex items-center justify-between px-5 py-3.5">
                <div>
                  <div className="eyebrow mb-1">Packaging hierarchy</div>
                  <h2 className="flex items-center gap-2 text-[13px] font-semibold text-mist-100">
                    <Boxes size={13} className="text-steel" /> Case reconciliation
                  </h2>
                </div>
                <span className="mono text-[9.5px] text-mist-500">SSCC · packed vs received</span>
              </div>
              <div className="border-t border-white/[0.055]">
                {data.aggregation.map((item) => {
                  const missing = item.packing.filter((child) => !item.receiving.includes(child));
                  const ok = missing.length === 0;
                  return (
                    <div key={item.sscc} className="border-b border-white/[0.04] px-5 py-2.5 last:border-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="mono text-[10px] text-mist-300">{item.sscc.split(":").pop()}</span>
                        <span className={`chip ${ok ? "chip-mint" : "chip-amber"}`}>
                          {ok ? "reconciled" : `${missing.length} unaccounted`}
                        </span>
                        <span className="ml-auto mono text-[9.5px] text-mist-500">
                          {item.packing.length} packed / {item.receiving.length} received
                        </span>
                      </div>
                      {!ok && (
                        <div className="mt-1.5 flex flex-wrap gap-1">
                          {missing.slice(0, 8).map((child) => (
                            <span key={child} className="mono rounded bg-amber/[0.07] px-1.5 py-0.5 text-[8.5px] text-amber/80">
                              {child.split(".").pop()}
                            </span>
                          ))}
                          {missing.length > 8 && <span className="text-[8.5px] text-mist-600">+{missing.length - 8}</span>}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </Panel>
          )}

          {/* COMMERCIAL */}
          <Panel>
            <PanelHeader eyebrow="Reconciliation" title="Transaction information vs physical record" />
            <div className="mt-4 overflow-hidden rounded-md border border-white/[0.07]">
              <table className="w-full text-[11px]">
                <thead>
                  <tr className="border-b border-white/[0.06] bg-white/[0.02] text-left">
                    <th className="eyebrow !text-[9px] px-3 py-2">Attribute</th>
                    <th className="eyebrow !text-[9px] px-3 py-2">EPCIS / physical</th>
                    <th className="eyebrow !text-[9px] px-3 py-2">ASN / transaction</th>
                    <th className="eyebrow !text-[9px] px-3 py-2">State</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    { label: "Lot number", a: data.shipment.lot_number, b: line?.lot_number },
                    { label: "Expiry date", a: data.shipment.expiry_date, b: line?.expiry_date },
                    { label: "Quantity", a: data.shipment.expected_qty, b: line?.qty },
                    { label: "GTIN", a: data.shipment.gtin, b: line?.gtin },
                  ].map((row) => {
                    const mismatch = String(row.a ?? "") !== String(row.b ?? "");
                    return (
                      <tr key={row.label} className="border-b border-white/[0.04] last:border-0">
                        <td className="px-3 py-2 text-mist-400">{row.label}</td>
                        <td className="mono px-3 py-2 text-mist-200">{String(row.a ?? "—")}</td>
                        <td className="mono px-3 py-2 text-mist-200">{String(row.b ?? "—")}</td>
                        <td className="px-3 py-2">
                          {mismatch ? (
                            <span className="chip chip-amber">differs</span>
                          ) : (
                            <span className="chip chip-mint">match</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>

        {/* RIGHT RAIL */}
        <div className="space-y-4 lg:col-span-4">
          <Panel>
            <div className="eyebrow mb-2">Case state</div>
            <div className="flex items-center justify-between">
              <StatusPill status={exception.status} />
              <span className="mono text-[9.5px] text-mist-600">{exception.id}</span>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-3">
              <div>
                <div className="eyebrow !text-[9px]">Detected</div>
                <div className="mt-1 text-[11px] text-mist-200">{dateTime(exception.detected_at)}</div>
              </div>
              <div>
                <div className="eyebrow !text-[9px]">Ship date</div>
                <div className="mt-1 text-[11px] text-mist-200">{shortDate(exception.shipment.ship_date)}</div>
              </div>
              <div>
                <div className="eyebrow !text-[9px]">Received</div>
                <div className="mt-1 text-[11px] text-mist-200">{shortDate(exception.shipment.receive_date)}</div>
              </div>
              <div>
                <div className="eyebrow !text-[9px]">Approval</div>
                <div className="mt-1 text-[11px] text-mist-200">{proposal?.requires_approval ? "Required" : "—"}</div>
              </div>
            </div>
            {exception.suspect && (
              <div className="mt-4 rounded-md border border-crimson/20 bg-crimson/[0.04] px-3 py-2">
                <div className="flex items-center justify-between">
                  <span className="eyebrow !text-[9px] !text-[#d99c9c]">24h clock</span>
                  <Countdown deadline={deadline} compact />
                </div>
                <div className="mono mt-1 text-[9px] text-[#b98a8a]">{deadline ? dateTime(deadline) : "—"}</div>
              </div>
            )}
          </Panel>

          {/* GUARDRAIL */}
          <Panel flush>
            <div className="flex items-center justify-between px-4 py-3">
              <div className="flex items-center gap-1.5">
                <ShieldCheck size={13} className={guardrail?.passed ? "text-mint" : "text-crimson"} />
                <h2 className="text-[12px] font-semibold text-mist-100">Policy guardrail</h2>
              </div>
              <span className={`chip ${guardrail?.passed ? "chip-mint" : "chip-crimson"}`}>
                {guardrail ? (guardrail.passed ? "passed" : "blocked") : "not run"}
              </span>
            </div>
            <div className="border-t border-white/[0.055]">
              {guardrail ? (
                guardrail.checks.map((check: GuardrailCheck) => (
                  <div key={check.control} className="flex items-start gap-2.5 border-b border-white/[0.04] px-4 py-2.5 last:border-0">
                    {check.passed ? (
                      <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-mint" />
                    ) : (
                      <XCircle size={13} className="mt-0.5 shrink-0 text-crimson" />
                    )}
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="mono text-[9px] text-mist-500">{check.control}</span>
                        <span className="text-[11px] font-medium text-mist-200">{check.label}</span>
                      </div>
                      <div className="mt-0.5 text-[10px] leading-relaxed text-mist-500">{check.detail}</div>
                    </div>
                  </div>
                ))
              ) : (
                <div className="px-4 py-5 text-[10.5px] text-mist-600">Guardrail runs with the agent workflow.</div>
              )}
            </div>
            {guardrail && guardrail.overrides.length > 0 && (
              <div className="border-t border-crimson/20 bg-crimson/[0.04] px-4 py-2.5">
                <div className="eyebrow !text-[9px] !text-[#d99c9c]">Overrides applied</div>
                {guardrail.overrides.map((override) => (
                  <div key={override} className="mt-1 flex items-start gap-1.5 text-[10px] leading-relaxed text-[#d99c9c]">
                    <AlertTriangle size={10} className="mt-0.5 shrink-0" /> {override}
                  </div>
                ))}
              </div>
            )}
            <div className="mono border-t border-white/[0.055] px-4 py-2 text-[8.5px] text-mist-600">
              signature {guardrail?.signature ?? "—"}
            </div>
          </Panel>

          {proposal?.critic && <CriticCard critic={proposal.critic} />}

          {/* AGENT TRACE */}
          <AgentTraceReplay trace={data.trace} run={data.run} />

          {/* SHIPMENT */}
          <Panel>
            <div className="eyebrow mb-2">Shipment</div>
            <div className="space-y-2 text-[11px]">
              {[
                ["Product", data.product?.name ?? "—"],
                ["GTIN", data.shipment.gtin],
                ["Lot", data.shipment.lot_number],
                ["Expiry", shortDate(data.shipment.expiry_date)],
                ["Quantity", `${data.shipment.expected_qty} units`],
                ["Source", data.exception.source?.name],
                ["Destination", data.exception.destination?.name],
              ].map(([label, value]) => (
                <div key={label} className="flex items-start justify-between gap-3">
                  <span className="text-mist-500">{label}</span>
                  <span className="max-w-[200px] truncate text-right text-mist-200">{value}</span>
                </div>
              ))}
            </div>
            <div className="mt-3 border-t border-white/[0.055] pt-2.5">
              <div className="flex items-center justify-between">
                <span className="text-[10.5px] text-mist-500">Partner history</span>
                <span className="mono text-[10px] text-mist-300">{data.partner_history.exceptions} prior</span>
              </div>
              <div className="mt-1.5 flex flex-wrap gap-1">
                {Object.entries(data.partner_history.by_type).slice(0, 5).map(([type, count]) => (
                  <span key={type} className="chip !h-[18px] !text-[9px]">
                    {type} · {count}
                  </span>
                ))}
                {Object.keys(data.partner_history.by_type).length === 0 && (
                  <span className="text-[9.5px] text-mist-600">No prior exceptions on your lanes.</span>
                )}
              </div>
            </div>
          </Panel>

          {data.related_exceptions.length > 0 && (
            <Panel>
              <div className="eyebrow mb-2">Same shipment</div>
              <div className="space-y-1">
                {data.related_exceptions.map((item) => (
                  <Link
                    key={item.id}
                    to={`/exceptions/${item.id}`}
                    className="row-hover flex items-center gap-2 rounded px-1.5 py-1.5 -mx-1.5"
                  >
                    <SeverityDot severity={item.severity} size={5} />
                    <span className="mono text-[10px] text-mist-400">{item.id}</span>
                    <TypeChip type={item.type} />
                    <span className="ml-auto text-[9px] text-mist-600">{item.status.replace(/_/g, " ")}</span>
                  </Link>
                ))}
              </div>
            </Panel>
          )}

          <Panel flush>
            <div className="flex items-center justify-between px-4 py-3">
              <h2 className="text-[12px] font-semibold text-mist-100">Audit</h2>
              <Link to="/audit" className="text-[10px] text-mist-500 hover:text-mist-200">
                Full trail <ExternalLink size={9} className="ml-0.5 inline" />
              </Link>
            </div>
            <div className="border-t border-white/[0.055]">
              {data.audit.slice(0, 6).map((entry) => (
                <div key={entry.seq} className="border-b border-white/[0.04] px-4 py-2 last:border-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="mono text-[9.5px] text-mist-300">{entry.action}</span>
                    <span className="mono text-[8.5px] text-mist-600">{relativeTime(entry.ts)}</span>
                  </div>
                  <div className="mt-0.5 truncate text-[9.5px] text-mist-600">
                    {entry.actor} · {entry.hash.slice(0, 10)}
                  </div>
                </div>
              ))}
            </div>
          </Panel>
        </div>
      </div>

      {/* DECISION MODALS */}
      <ApproveModal
        open={decision === "approve"}
        onClose={() => setDecision(null)}
        busy={busy === "approve"}
        onConfirm={(note) => act("approve", { note })}
        action={proposal?.proposed_action ?? ""}
      />
      <EditModal
        open={decision === "edit"}
        onClose={() => setDecision(null)}
        busy={busy === "edit"}
        initial={{
          root_cause: proposal?.root_cause ?? "",
          proposed_action: proposal?.proposed_action ?? "",
          draft_partner_message: proposal?.draft_partner_message ?? "",
        }}
        onConfirm={(payload) => act("edit", payload)}
      />
      <RejectModal
        open={decision === "reject"}
        onClose={() => setDecision(null)}
        busy={busy === "reject"}
        onConfirm={(reason) => act("reject", { reason })}
      />
      <EventModal eventId={eventId} payload={rawEvent} onClose={() => setEventId(null)} />
    </div>
  );
}

/* ------------------------------------------------------------------ modals */

function ApproveModal({
  open,
  onClose,
  onConfirm,
  busy,
  action,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: (note: string) => void;
  busy: boolean;
  action: string;
}) {
  const [note, setNote] = useState("");
  useEffect(() => {
    if (open) setNote("");
  }, [open]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Approve this proposal"
      eyebrow={actionLabel(action)}
      footer={
        <>
          <button className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-primary" onClick={() => onConfirm(note)} disabled={busy}>
            {busy ? <Spinner /> : <Check size={13} />} Approve & record
          </button>
        </>
      }
    >
      <p className="text-[11.5px] leading-relaxed text-mist-400">
        Approval records your identity, releases the partner message for sending, and closes the exception. The
        corrective EPCIS draft is <span className="text-mist-200">not</span> committed to partner data.
      </p>
      <label className="eyebrow mt-4 mb-1.5 block">Decision note (optional)</label>
      <textarea
        className="field"
        rows={3}
        value={note}
        onChange={(event) => setNote(event.target.value)}
        placeholder="e.g. Confirmed with the manufacturer's serialization lead…"
      />
    </Modal>
  );
}

function EditModal({
  open,
  onClose,
  onConfirm,
  busy,
  initial,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: (payload: Record<string, unknown>) => void;
  busy: boolean;
  initial: { root_cause: string; proposed_action: string; draft_partner_message: string };
}) {
  const [form, setForm] = useState(initial);
  useEffect(() => {
    if (open) setForm(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit and approve"
      eyebrow="Analyst correction"
      width={600}
      footer={
        <>
          <button className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-primary" onClick={() => onConfirm(form)} disabled={busy}>
            {busy ? <Spinner /> : <Check size={13} />} Save & approve
          </button>
        </>
      }
    >
      <div className="space-y-3">
        <div>
          <label className="eyebrow mb-1.5 block">Root cause</label>
          <textarea
            className="field"
            rows={4}
            value={form.root_cause}
            onChange={(event) => setForm({ ...form, root_cause: event.target.value })}
          />
        </div>
        <div>
          <label className="eyebrow mb-1.5 block">Action</label>
          <select
            className="field"
            value={form.proposed_action}
            onChange={(event) => setForm({ ...form, proposed_action: event.target.value })}
          >
            {ACTIONS.map((action) => (
              <option key={action} value={action}>
                {actionLabel(action)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="eyebrow mb-1.5 block">Partner message</label>
          <textarea
            className="field"
            rows={5}
            value={form.draft_partner_message}
            onChange={(event) => setForm({ ...form, draft_partner_message: event.target.value })}
          />
        </div>
        <p className="text-[10px] leading-relaxed text-mist-600">
          Edits are re-checked against the action allow-list. Suspect cases can only be escalated.
        </p>
      </div>
    </Modal>
  );
}

function RejectModal({
  open,
  onClose,
  onConfirm,
  busy,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: (reason: string) => void;
  busy: boolean;
}) {
  const [reason, setReason] = useState("");
  useEffect(() => {
    if (open) setReason("");
  }, [open]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Reject this proposal"
      eyebrow="Reason required"
      footer={
        <>
          <button className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button className="btn btn-danger" onClick={() => onConfirm(reason)} disabled={busy || reason.trim().length < 4}>
            {busy ? <Spinner /> : <X size={13} />} Reject proposal
          </button>
        </>
      }
    >
      <p className="text-[11.5px] leading-relaxed text-mist-400">
        The reason is stored as a negative example and written to the append-only audit log. The case is closed,
        not resolved.
      </p>
      <label className="eyebrow mt-4 mb-1.5 block">Why is this wrong?</label>
      <textarea
        className="field"
        rows={4}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        placeholder="e.g. Partner already supplied the corrected aggregation by phone…"
      />
    </Modal>
  );
}

function EventModal({
  eventId,
  payload,
  onClose,
}: {
  eventId: string | null;
  payload: Record<string, unknown> | null;
  onClose: () => void;
}) {
  return (
    <Modal
      open={Boolean(eventId)}
      onClose={onClose}
      title={eventId ?? "Event"}
      eyebrow="Raw EPCIS evidence"
      width={700}
      footer={
        <div className="mr-auto flex items-center gap-2">
          <span className="chip chip-steel">EPCIS 2.0</span>
          <span className="text-[10px] text-mist-600">Tenant-visible fields only</span>
        </div>
      }
    >
      {payload ? (
        <>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[11px] text-mist-400">
              {String(payload.step ?? payload.biz_step ?? "")} · {String(payload.event_time ?? "")}
            </span>
            <CopyButton value={JSON.stringify(payload.raw ?? payload, null, 2)} />
          </div>
          <pre className="max-h-[420px] overflow-auto rounded-md border border-white/[0.07] bg-ink-1000/70 p-3 font-mono text-[10.5px] leading-relaxed text-mist-300">
            {JSON.stringify(payload.raw ?? payload, null, 2)}
          </pre>
        </>
      ) : (
        <div className="flex items-center gap-2 py-6 text-[11.5px] text-mist-500">
          <Spinner /> Loading signed evidence…
        </div>
      )}
    </Modal>
  );
}

