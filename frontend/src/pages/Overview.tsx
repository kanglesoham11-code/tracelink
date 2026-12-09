import { Link } from "react-router-dom";
import {
  ArrowUpRight,
  Clock3,
  Network as NetworkIcon,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { AreaChart, BarsChart, Countdown, MixBars, Sparkline } from "../components/charts";
import { PartnerRiskBoard } from "../components/ai";
import { EmptyState, ErrorState, Panel, PanelHeader, SeverityDot, Skeleton, StatusPill, TypeChip } from "../components/ui";
import { ageLabel, compactNumber, pct, relativeTime, stepLabel } from "../lib/format";
import { useApi } from "../lib/useApi";
import type { OverviewData } from "../types";

const KPI_TONE = {
  open: "#d7f26a",
  awaiting: "#7fb6d9",
  suspect: "#ff6b6b",
  recall: "#6fe3b4",
};

export function Overview() {
  const { data, loading, error, reload } = useApi<OverviewData>("/overview");

  if (error) {
    return (
      <div className="mx-auto max-w-[1560px] px-5 py-6 lg:px-7">
        <ErrorState message={error} onRetry={reload} />
      </div>
    );
  }

  if (loading || !data) {
    return (
      <div className="mx-auto max-w-[1560px] space-y-4 px-5 py-6 lg:px-7">
        <Skeleton className="h-[118px] w-full" />
        <div className="grid gap-4 lg:grid-cols-12">
          <Skeleton className="h-[300px] lg:col-span-7" />
          <Skeleton className="h-[300px] lg:col-span-5" />
        </div>
        <div className="grid gap-4 lg:grid-cols-12">
          <Skeleton className="h-[240px] lg:col-span-7" />
          <Skeleton className="h-[240px] lg:col-span-5" />
        </div>
      </div>
    );
  }

  const eventsSeries = data.throughput.map((point) => ({ label: point.day.slice(5), value: point.events }));
  const exceptionSeries = data.exception_days.map((point) => ({ label: point.day.slice(5), value: point.count }));
  const spark = exceptionSeries.map((point) => point.value);
  const suspectCount = data.suspect_cases.length;

  return (
    <div className="mx-auto max-w-[1560px] space-y-4 px-5 py-5 lg:px-7">
      {/* KPI strip */}
      <div className="panel grid grid-cols-2 overflow-hidden lg:grid-cols-4">
        {[
          {
            label: "Open exceptions",
            value: data.kpis.open,
            note: `${data.kpis.total} lifetime in your scope`,
            color: KPI_TONE.open,
            spark,
          },
          {
            label: "Awaiting your decision",
            value: data.kpis.awaiting,
            note: "agent proposal ready",
            color: KPI_TONE.awaiting,
            spark,
          },
          {
            label: "Suspect in flight",
            value: data.kpis.suspect,
            note: "24h notification clock",
            color: KPI_TONE.suspect,
            spark: data.suspect_cases.map((item) => (item.deadline ? 1 : 0)),
          },
        ].map((kpi, index) => (
          <div
            key={kpi.label}
            className={`relative p-4 lg:p-5 ${index > 0 ? "border-l border-white/[0.06]" : ""} ${
              index === 1 ? "border-l-0 lg:border-l" : ""
            } ${index >= 2 ? "border-t border-white/[0.06] lg:border-t-0" : ""}`}
          >
            <div className="flex items-center gap-1.5">
              <span className="h-1 w-1 rounded-full" style={{ background: kpi.color }} />
              <span className="eyebrow">{kpi.label}</span>
            </div>
            <div className="mt-2 flex items-end justify-between gap-3">
              <div>
                <div className="tnum text-[28px] font-semibold leading-none tracking-[-0.04em] text-mist-50">
                  {kpi.value}
                </div>
                <div className="mt-1.5 text-[10px] text-mist-500">{kpi.note}</div>
              </div>
              <div className="h-8 w-[92px] opacity-80">
                <Sparkline values={kpi.spark.length ? kpi.spark : [0, 0, 0]} color={kpi.color} />
              </div>
            </div>
          </div>
        ))}
        <div className="relative border-t border-white/[0.06] p-4 lg:border-l lg:border-t-0 lg:p-5">
          <div className="flex items-center gap-1.5">
            <span className="h-1 w-1 rounded-full" style={{ background: KPI_TONE.recall }} />
            <span className="eyebrow">Detection quality</span>
          </div>
          <div className="mt-2">
            <div className="flex items-baseline gap-2">
              <span className="tnum text-[28px] font-semibold leading-none tracking-[-0.04em] text-mist-50">
                {pct(data.kpis.detection_recall, 0)}
              </span>
              <span className="text-[10px] text-mist-500">recall</span>
            </div>
            <div className="mt-2.5 h-[3px] w-full overflow-hidden rounded-full bg-white/[0.06]">
              <div
                className="h-full rounded-full"
                style={{ width: `${data.kpis.detection_recall * 100}%`, background: KPI_TONE.recall }}
              />
            </div>
            <div className="mt-1.5 flex justify-between text-[9.5px] text-mist-600">
              <span>precision {pct(data.kpis.detection_precision, 1)}</span>
              <span>{data.kpis.partner_count} partners</span>
            </div>
          </div>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        {/* mix */}
        <Panel className="lg:col-span-7">
          <PanelHeader
            eyebrow="Detection mix"
            title="Where the network is breaking"
            action={
              <Link to="/queue" className="btn btn-ghost btn-sm">
                Queue <ArrowUpRight size={12} />
              </Link>
            }
          />
          <div className="mt-5">
            <MixBars items={data.mix} />
          </div>
          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-white/[0.055] pt-3.5">
            {["critical", "high", "medium", "low"].map((severity) => (
              <span key={severity} className="flex items-center gap-1.5 text-[10px] capitalize text-mist-500">
                <SeverityDot severity={severity} size={5} />
                {severity}
              </span>
            ))}
            <span className="ml-auto text-[10px] text-mist-600">
              rules E1–E10 · deterministic · idempotent
            </span>
          </div>
        </Panel>

        {/* suspect clock */}
        <Panel className="lg:col-span-5" flush>
          <div className="flex items-start justify-between gap-3 p-5 pb-3">
            <div>
              <div className="eyebrow mb-1.5">Regulated clock</div>
              <h2 className="flex items-center gap-2 text-[13.5px] font-semibold tracking-[-0.01em] text-mist-100">
                Suspect product
                {suspectCount > 0 && (
                  <span className="suspect-pulse h-1.5 w-1.5 rounded-full bg-crimson" />
                )}
              </h2>
            </div>
            {suspectCount > 0 && (
              <span className="chip chip-crimson">{suspectCount} active</span>
            )}
          </div>
          {data.suspect_cases.length === 0 ? (
            <EmptyState
              icon={<ShieldAlert size={20} />}
              title="No suspect product in flight"
              body="E5 and E8 cases are force-escalated by the guardrail, never by the model."
            />
          ) : (
            <div className="max-h-[268px] overflow-y-auto px-2 pb-2">
              {data.suspect_cases.map((item) => (
                <Link
                  key={item.id}
                  to={`/exceptions/${item.id}`}
                  className="row-hover flex items-center gap-3 rounded-md border-l-2 border-crimson/60 px-3 py-2.5"
                >
                  <TypeChip type={item.type} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[11.5px] text-mist-200">{item.summary}</div>
                    <div className="mono mt-0.5 text-[9.5px] text-mist-600">
                      {item.id} · detected {relativeTime(item.detected_at)}
                    </div>
                  </div>
                  <div className="shrink-0 text-right">
                    <Countdown deadline={item.deadline} compact />
                    <div className="eyebrow mt-0.5 !text-[8.5px]">remaining</div>
                  </div>
                </Link>
              ))}
            </div>
          )}
          <div className="border-t border-white/[0.055] px-5 py-3 text-[10px] leading-relaxed text-mist-600">
            Escalation and the clock are enforced in <span className="mono text-mist-400">guardrail.enforce()</span>,
            not in a prompt.
          </div>
        </Panel>

        {/* throughput */}
        <Panel className="lg:col-span-7">
          <PanelHeader
            eyebrow="Ingestion"
            title="EPCIS event flow"
            action={<span className="mono text-[10px] text-mist-500">last 14 days</span>}
          />
          <div className="mt-4 flex items-baseline gap-3">
            <span className="tnum text-[22px] font-semibold tracking-[-0.03em] text-mist-50">
              {compactNumber(data.throughput.reduce((total, point) => total + point.events, 0))}
            </span>
            <span className="text-[10.5px] text-mist-500">events visible to your tenant</span>
          </div>
          <div className="mt-1">
            <AreaChart data={eventsSeries} />
          </div>
          <div className="mt-1 flex justify-between text-[9px] text-mist-600">
            {eventsSeries
              .filter((_, index) => index % Math.max(1, Math.ceil(eventsSeries.length / 6)) === 0)
              .map((point) => (
                <span key={point.label} className="mono">
                  {point.label}
                </span>
              ))}
          </div>
          <div className="mt-4 grid grid-cols-2 gap-4 border-t border-white/[0.055] pt-3.5">
            <div>
              <div className="eyebrow mb-2">Exceptions / day</div>
              <BarsChart data={exceptionSeries} height={54} color="#d7f26a" />
            </div>
            <div>
              <div className="eyebrow mb-2">Network lanes</div>
              <div className="space-y-1">
                {data.links.slice(0, 3).map((link) => (
                  <div key={`${link.source_tenant_id}-${link.dest_tenant_id}`} className="flex items-center gap-2 text-[10px]">
                    <span className="truncate text-mist-400">{link.source_name}</span>
                    <span className="mono text-mist-600">{link.shipments}</span>
                    <span className="truncate text-mist-400">{link.dest_name}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </Panel>

        {/* decision queue */}
        <Panel className="lg:col-span-5" flush>
          <div className="flex items-center justify-between p-5 pb-3">
            <div>
              <div className="eyebrow mb-1.5">Human in the loop</div>
              <h2 className="text-[13.5px] font-semibold tracking-[-0.01em] text-mist-100">Needs a decision</h2>
            </div>
            <Link to="/queue" className="btn btn-ghost btn-sm">
              All <ArrowUpRight size={12} />
            </Link>
          </div>
          {data.queue.length === 0 ? (
            <EmptyState icon={<Clock3 size={20} />} title="Queue is clear" body="No open exceptions in your tenant scope." />
          ) : (
            <div className="divide-y divide-white/[0.05] border-t border-white/[0.05]">
              {data.queue.slice(0, 6).map((item) => (
                <Link key={item.id} to={`/exceptions/${item.id}`} className="row-hover flex items-center gap-3 px-5 py-2.5">
                  <SeverityDot severity={item.severity} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="mono text-[10px] text-mist-500">{item.id}</span>
                      <TypeChip type={item.type} />
                      {item.suspect ? <span className="chip chip-crimson">suspect</span> : null}
                    </div>
                    <div className="mt-0.5 truncate text-[11.5px] text-mist-200">{item.product_name}</div>
                    <div className="mono mt-0.5 text-[9px] text-mist-600">
                      {item.po_number} · {item.shipment_id}
                    </div>
                  </div>
                  <div className="shrink-0 text-right">
                    <div className="text-[10px] text-mist-400">{ageLabel(item.age_seconds)}</div>
                    <div className="mt-0.5 text-[9px] text-mist-600">{item.proposed_action ? "proposal ready" : "new"}</div>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </Panel>

        {/* live feed */}
        <Panel className="lg:col-span-7" flush>
          <div className="flex items-center justify-between p-5 pb-3">
            <div>
              <div className="eyebrow mb-1.5">Capture ledger</div>
              <h2 className="flex items-center gap-2 text-[13.5px] font-semibold tracking-[-0.01em] text-mist-100">
                Live EPCIS stream
                <span className="h-1 w-1 animate-pulse rounded-full bg-mint" />
              </h2>
            </div>
            <span className="mono text-[9.5px] text-mist-500">tenant-scoped</span>
          </div>
          <div className="border-t border-white/[0.05]">
            {data.recent_events.slice(0, 8).map((event) => (
              <div key={event.id} className="row-hover flex items-center gap-3 px-5 py-[7px]">
                <span className="mono w-[86px] shrink-0 text-[9.5px] text-mist-600">{event.id.replace("EVT-", "E-")}</span>
                <span className={`chip !h-[19px] shrink-0 ${
                  ["shipping", "receiving"].includes(event.biz_step) ? "chip-steel" : ""
                }`}>
                  {stepLabel(event.biz_step)}
                </span>
                <span className="min-w-0 flex-1 truncate text-[11px] text-mist-300">{event.product_name}</span>
                <span className="hidden truncate text-[10px] text-mist-500 sm:block sm:w-[150px]">{event.tenant_name}</span>
                <span className="mono shrink-0 text-[9.5px] text-mist-600">{relativeTime(event.event_time)}</span>
              </div>
            ))}
          </div>
        </Panel>

        {/* network */}
        <Panel className="lg:col-span-5">
          <PanelHeader eyebrow="Trading network" title="Relationship lanes" action={<NetworkIcon size={14} className="text-mist-600" />} />
          <div className="mt-4 space-y-2.5">
            {data.links.slice(0, 7).map((link) => {
              const max = Math.max(...data.links.map((item) => item.shipments), 1);
              return (
                <div key={`${link.source_tenant_id}-${link.dest_tenant_id}`}>
                  <div className="flex items-baseline justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5 text-[10.5px]">
                      <span className="truncate text-mist-300">{link.source_name}</span>
                      <span className="text-mist-600">→</span>
                      <span className="truncate text-mist-200">{link.dest_name}</span>
                    </div>
                    <span className="tnum shrink-0 text-[10px] text-mist-500">{link.shipments}</span>
                  </div>
                  <div className="mt-1 h-[3px] overflow-hidden rounded-full bg-white/[0.05]">
                    <div
                      className="h-full rounded-full bg-steel/70"
                      style={{ width: `${(link.shipments / max) * 100}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
          <div className="mt-4 border-t border-white/[0.055] pt-3 text-[10px] leading-relaxed text-mist-600">
            Evidence is only readable by the two parties on a shipment. Manufacturing steps stay with their
            submitting tenant.
          </div>
        </Panel>
      </div>

      <PartnerRiskBoard />

      <div className="flex items-center justify-between pb-2 text-[10px] text-mist-600">
        <span className="flex items-center gap-1.5">
          <Sparkles size={11} className="text-signal/70" />
          Every proposal cites verifiable event ids. Nothing is released without approval.
        </span>
        <span className="mono">{data.tenant.name}</span>
      </div>
    </div>
  );
}
