import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ChevronRight, Filter, Inbox, RefreshCw, Search, Sparkles } from "lucide-react";
import { EmptyState, ErrorState, Panel, SeverityDot, Skeleton, Spinner, StatusPill, TypeChip } from "../components/ui";
import { api } from "../lib/api";
import { ageLabel, actionLabel, statusLabel } from "../lib/format";
import { useApi } from "../lib/useApi";
import type { ExceptionItem } from "../types";

const STATUS_TABS = [
  { key: "active", label: "Active" },
  { key: "awaiting_approval", label: "Awaiting decision" },
  { key: "needs_human", label: "Needs human" },
  { key: "resolved", label: "Approved" },
  { key: "closed", label: "Closed" },
  { key: "", label: "All" },
];

const TYPES = ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10"];

export function Queue() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const [search, setSearch] = useState(params.get("q") ?? "");
  const [debounced, setDebounced] = useState(search);
  const status = params.get("status") ?? "active";
  const type = params.get("type") ?? "";
  const severity = params.get("severity") ?? "";
  const q = params.get("q") ?? "";
  const [limit, setLimit] = useState(50);
  const [ask, setAsk] = useState("");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState<null | {
    explanation: string;
    model: string;
    items: { id: string; type: string; summary: string; status: string; severity: string }[];
    filters: { exception_types: string[]; partner_name: string; date_range_days: number; status: string };
    total: number;
  }>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebounced(search);
      if ((params.get("q") ?? "") !== search) {
        const next = new URLSearchParams(params);
        if (search) next.set("q", search);
        else next.delete("q");
        setParams(next, { replace: true });
      }
    }, 260);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  useEffect(() => {
    setLimit(50);
  }, [status, type, severity, q]);

  const query = useMemo(() => {
    const search = new URLSearchParams();
    if (status) search.set("status", status);
    if (type) search.set("type", type);
    if (severity) search.set("severity", severity);
    if (q) search.set("q", q);
    search.set("limit", String(limit));
    return `/exceptions?${search.toString()}`;
  }, [status, type, severity, q, limit]);

  const { data, loading, error, reload } = useApi<{
    items: ExceptionItem[];
    total: number;
    facets: { status: Record<string, number>; type: Record<string, number> };
    action_allow_list: string[];
  }>(query);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  };

  const askSentinel = async () => {
    if (ask.trim().length < 2) return;
    setAsking(true);
    setAnswer(null);
    try {
      setAnswer(await api.post("/query", { text: ask.trim() }));
    } catch {
      setAnswer(null);
    } finally {
      setAsking(false);
    }
  };

  const activeCount = Object.entries(data?.facets.status ?? {}).reduce(
    (total, [key, value]) => (key === "resolved" || key === "closed" ? total : total + value),
    0,
  );

  return (
    <div className="mx-auto max-w-[1560px] px-5 py-5 lg:px-7">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-baseline gap-3">
          <h2 className="text-[19px] font-semibold tracking-[-0.025em] text-mist-50">Case queue</h2>
          <span className="mono text-[10.5px] text-mist-500">
            {data ? `${data.total} in view` : "…"} · {activeCount} active in scope
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button className="btn btn-ghost btn-sm" onClick={reload} title="Refresh">
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
          </button>
          <Link to="/evaluation" className="btn btn-secondary btn-sm">
            Quality report
          </Link>
        </div>
      </div>

      <Panel className="mb-4" flush>
        <div className="flex flex-wrap items-center gap-2 px-4 py-3">
          <Sparkles size={13} className="shrink-0 text-signal" />
          <span className="text-[11px] font-medium text-mist-200">Ask Sentinel</span>
          <span className="hidden text-[10px] text-mist-600 sm:block">
            natural language → typed filters, never SQL
          </span>
          <div className="ml-auto flex min-w-[260px] flex-1 items-center gap-1.5 sm:max-w-[560px]">
            <input
              className="field !h-8 !text-[11px]"
              placeholder="Show duplicate serial cases from Arcadia Pharma in the last 7 days"
              value={ask}
              onChange={(event) => setAsk(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void askSentinel();
              }}
            />
            <button className="btn btn-secondary btn-sm shrink-0" onClick={() => void askSentinel()} disabled={asking || ask.trim().length < 2}>
              {asking ? <Spinner /> : <Search size={11} />} Ask
            </button>
          </div>
        </div>
        {answer && (
          <div className="border-t border-white/[0.055] px-4 py-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10.5px] text-mist-400">{answer.explanation}</span>
              <span className="mono ml-auto text-[8.5px] text-mist-600">{answer.model} · {answer.total} matches</span>
            </div>
            <div className="mt-1.5 flex flex-wrap gap-1">
              {answer.filters.exception_types.map((type) => (
                <span key={type} className="chip !h-[18px] !text-[9px]">{type}</span>
              ))}
              {answer.filters.partner_name && <span className="chip !h-[18px] !text-[9px]">{answer.filters.partner_name}</span>}
              <span className="chip !h-[18px] !text-[9px]">{answer.filters.date_range_days}d</span>
              <span className="chip !h-[18px] !text-[9px]">{answer.filters.status}</span>
            </div>
            <div className="mt-2 grid gap-1 sm:grid-cols-2">
              {answer.items.slice(0, 6).map((item) => (
                <Link
                  key={item.id}
                  to={`/exceptions/${item.id}`}
                  className="row-hover flex items-center gap-2 rounded px-1.5 py-1"
                >
                  <SeverityDot severity={item.severity} size={5} />
                  <span className="mono text-[9.5px] text-mist-400">{item.id}</span>
                  <TypeChip type={item.type} />
                  <span className="min-w-0 flex-1 truncate text-[10px] text-mist-500">{item.summary}</span>
                </Link>
              ))}
            </div>
          </div>
        )}
      </Panel>

      <Panel flush className="overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b border-white/[0.06] px-3 py-2.5">
          <div className="flex flex-1 flex-wrap items-center gap-1">
            {STATUS_TABS.map((tab) => {
              const count =
                tab.key === "active"
                  ? activeCount || undefined
                  : tab.key
                    ? data?.facets.status[tab.key]
                    : undefined;
              return (
                <button
                  key={tab.key || "all"}
                  className={`flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[11px] transition ${
                    status === tab.key
                      ? "bg-white/[0.08] text-mist-50"
                      : "text-mist-400 hover:bg-white/[0.04] hover:text-mist-200"
                  }`}
                  onClick={() => setParam("status", tab.key)}
                >
                  {tab.label}
                  {count !== undefined && count > 0 && (
                    <span className={`tnum text-[9.5px] ${status === tab.key ? "text-signal" : "text-mist-600"}`}>
                      {count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          <div className="flex items-center gap-1.5">
            <div className="relative">
              <Search size={12} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-mist-600" />
              <input
                className="field !h-7 !w-[200px] !pl-7 !text-[11px]"
                placeholder="ID, PO, shipment…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
            <select
              className="field !h-7 !w-auto !text-[11px] !text-mist-300"
              value={type}
              onChange={(event) => setParam("type", event.target.value)}
            >
              <option value="">All rules</option>
              {TYPES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
            <select
              className="field !h-7 !w-auto !text-[11px] !text-mist-300"
              value={severity}
              onChange={(event) => setParam("severity", event.target.value)}
            >
              <option value="">Any severity</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
            {(type || severity || q) && (
              <button
                className="btn btn-ghost btn-sm"
                onClick={() => {
                  setSearch("");
                  setParams(new URLSearchParams(status ? { status } : {}));
                }}
              >
                Clear
              </button>
            )}
          </div>
        </div>

        {error ? (
          <div className="p-4">
            <ErrorState message={error} onRetry={reload} />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1020px] border-collapse">
              <thead>
                <tr className="border-b border-white/[0.06] text-left">
                  {["Exception", "Partner lane", "Product", "Severity", "Proposal", "Age", "Status", ""].map((header) => (
                    <th
                      key={header}
                      className="eyebrow whitespace-nowrap px-4 py-2.5 !text-[9px] !tracking-[0.12em] first:pl-5"
                    >
                      {header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {loading && !data
                  ? Array.from({ length: 8 }).map((_, index) => (
                      <tr key={index} className="border-b border-white/[0.04]">
                        <td colSpan={8} className="px-5 py-3">
                          <Skeleton className="h-6 w-full" />
                        </td>
                      </tr>
                    ))
                  : (data?.items ?? []).map((item) => (
                      <tr
                        key={item.id}
                        className="row-hover group cursor-pointer border-b border-white/[0.04] last:border-0"
                        onClick={() => navigate(`/exceptions/${item.id}`)}
                      >
                        <td className="px-4 py-2.5 pl-5">
                          <div className="flex items-center gap-1.5">
                            <span className="mono text-[10.5px] text-mist-300">{item.id}</span>
                            <TypeChip type={item.type} />
                            {item.suspect ? <span className="chip chip-crimson">suspect</span> : null}
                          </div>
                          <div className="mt-0.5 max-w-[310px] truncate text-[10.5px] text-mist-500">{item.summary}</div>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="max-w-[210px] truncate text-[11px] text-mist-300">{item.source?.name}</div>
                          <div className="mt-0.5 flex items-center gap-1 text-[9.5px] text-mist-600">
                            <span>→</span>
                            <span className="max-w-[180px] truncate">{item.destination?.name}</span>
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="max-w-[190px] truncate text-[11px] text-mist-200">{item.product?.name ?? "—"}</div>
                          <div className="mono mt-0.5 text-[9px] text-mist-600">
                            {item.shipment.po_number} · {item.shipment.id}
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          <span className="flex items-center gap-1.5 text-[10.5px] capitalize text-mist-300">
                            <SeverityDot severity={item.severity} />
                            {item.severity}
                          </span>
                        </td>
                        <td className="px-4 py-2.5">
                          {item.proposal ? (
                            <>
                              <div className="max-w-[170px] truncate text-[10.5px] text-mist-200">
                                {actionLabel(item.proposal.action)}
                              </div>
                              <div className="mt-0.5 flex items-center gap-1.5">
                                <div className="h-[2px] w-10 overflow-hidden rounded-full bg-white/[0.07]">
                                  <div
                                    className="h-full bg-signal/70"
                                    style={{ width: `${item.proposal.confidence * 100}%` }}
                                  />
                                </div>
                                <span className="tnum text-[9px] text-mist-600">
                                  {Math.round(item.proposal.confidence * 100)}%
                                </span>
                              </div>
                            </>
                          ) : (
                            <span className="text-[10px] text-mist-600">not investigated</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <span className="tnum text-[10.5px] text-mist-400">{ageLabel(item.age_seconds)}</span>
                        </td>
                        <td className="px-4 py-2.5">
                          <StatusPill status={item.status} />
                        </td>
                        <td className="px-3 py-2.5 pr-4 text-right">
                          <ChevronRight
                            size={13}
                            className="text-mist-700 transition group-hover:translate-x-0.5 group-hover:text-mist-300"
                          />
                        </td>
                      </tr>
                    ))}
              </tbody>
            </table>
            {!loading && data && data.items.length === 0 && (
              <EmptyState
                icon={<Inbox size={22} />}
                title="Nothing matches this view"
                body="Try a different status, rule or search term. Active cases are the default view."
              />
            )}
          </div>
        )}

        <div className="flex items-center justify-between border-t border-white/[0.06] px-5 py-2.5">
          <span className="text-[10px] text-mist-600">
            {data ? `Showing ${data.items.length} of ${data.total}` : "Loading"} · sorted by severity, then recency
          </span>
          <div className="flex items-center gap-1.5">
            {data && data.total > data.items.length && (
              <button className="btn btn-secondary btn-sm" onClick={() => setLimit((value) => value + 50)}>
                Load more
              </button>
            )}
            <span className="flex items-center gap-1 text-[9.5px] text-mist-600">
              <Filter size={10} /> tenant scoped
            </span>
          </div>
        </div>
      </Panel>
    </div>
  );
}
