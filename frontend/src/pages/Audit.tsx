import { useMemo, useState } from "react";
import { CheckCircle2, Fingerprint, Search, ShieldCheck } from "lucide-react";
import { EmptyState, ErrorState, Panel, Skeleton } from "../components/ui";
import { dateTime, relativeTime } from "../lib/format";
import { useApi } from "../lib/useApi";
import type { AuditEntry } from "../types";

const ACTION_TONE: Record<string, string> = {
  "exception.detected": "text-amber",
  "agent.run": "text-steel",
  "proposal.created": "text-steel",
  "proposal.approved": "text-mint",
  "proposal.edited_approved": "text-mint",
  "proposal.rejected": "text-crimson",
  "tool.call": "text-mist-400",
};

export function Audit() {
  const { data, loading, error, reload } = useApi<{
    items: AuditEntry[];
    chain: { valid: boolean; broken_at: number | null; count: number };
    tenant_id: string;
  }>("/audit?limit=160");
  const [query, setQuery] = useState("");
  const [action, setAction] = useState("all");

  const actions = useMemo(() => {
    const unique = new Set((data?.items ?? []).map((item) => item.action));
    return ["all", ...Array.from(unique).sort()];
  }, [data]);

  const items = useMemo(() => {
    return (data?.items ?? []).filter((item) => {
      if (action !== "all" && item.action !== action) return false;
      if (!query) return true;
      const haystack = `${item.actor} ${item.action} ${item.entity_id} ${item.entity_type}`.toLowerCase();
      return haystack.includes(query.toLowerCase());
    });
  }, [data, action, query]);

  return (
    <div className="mx-auto max-w-[1560px] px-5 py-5 lg:px-7">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-[19px] font-semibold tracking-[-0.025em] text-mist-50">Append-only ledger</h2>
          <p className="mt-1 max-w-[620px] text-[11.5px] leading-relaxed text-mist-500">
            Every detection, tool call, model step and analyst decision is written with a hash of the previous
            entry. Editing any historical row invalidates the chain from that point forward.
          </p>
        </div>
        {data && (
          <div
            className={`flex items-center gap-2 rounded-md border px-3 py-2 ${
              data.chain.valid
                ? "border-mint/25 bg-mint/[0.04]"
                : "border-crimson/30 bg-crimson/[0.05]"
            }`}
          >
            <ShieldCheck size={14} className={data.chain.valid ? "text-mint" : "text-crimson"} />
            <div>
              <div className="text-[10.5px] font-medium text-mist-200">
                {data.chain.valid ? "Chain intact" : `Broken at #${data.chain.broken_at}`}
              </div>
              <div className="mono text-[8.5px] text-mist-600">{data.chain.count} entries verified</div>
            </div>
          </div>
        )}
      </div>

      <Panel flush>
        <div className="flex flex-wrap items-center gap-2 border-b border-white/[0.06] px-3 py-2.5">
          <div className="relative">
            <Search size={12} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-mist-600" />
            <input
              className="field !h-7 !w-[230px] !pl-7 !text-[11px]"
              placeholder="Actor, entity, action…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>
          <select
            className="field !h-7 !w-auto !text-[11px] !text-mist-300"
            value={action}
            onChange={(event) => setAction(event.target.value)}
          >
            {actions.map((item) => (
              <option key={item} value={item}>
                {item === "all" ? "All actions" : item}
              </option>
            ))}
          </select>
          <span className="ml-auto text-[10px] text-mist-600">
            {items.length} of {data?.items.length ?? 0} entries
          </span>
        </div>

        {error ? (
          <div className="p-4">
            <ErrorState message={error} onRetry={reload} />
          </div>
        ) : loading ? (
          <div className="space-y-2 p-5">
            {Array.from({ length: 8 }).map((_, index) => (
              <Skeleton key={index} className="h-9 w-full" />
            ))}
          </div>
        ) : items.length === 0 ? (
          <EmptyState icon={<Fingerprint size={22} />} title="No matching audit entries" />
        ) : (
          <div>
            {items.map((item) => (
              <details key={item.seq} className="group border-b border-white/[0.04] last:border-0">
                <summary className="row-hover flex cursor-pointer list-none items-center gap-3 px-5 py-2.5">
                  <span className="mono w-8 shrink-0 text-[9px] text-mist-600">#{item.seq}</span>
                  <span className={`mono w-[190px] shrink-0 truncate text-[10px] ${ACTION_TONE[item.action] ?? "text-mist-300"}`}>
                    {item.action}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-[10.5px] text-mist-400">
                    {item.actor} <span className="text-mist-600">→</span>{" "}
                    <span className="mono text-mist-300">{item.entity_id}</span>
                  </span>
                  <span className="mono hidden shrink-0 text-[9px] text-mist-600 sm:block">
                    {item.hash.slice(0, 12)}
                  </span>
                  <span className="mono w-[108px] shrink-0 text-right text-[9px] text-mist-600" title={dateTime(item.ts)}>
                    {relativeTime(item.ts)}
                  </span>
                </summary>
                <div className="grid gap-4 bg-white/[0.012] px-5 py-3 sm:grid-cols-[1fr_260px]">
                  <pre className="max-h-[220px] overflow-auto rounded border border-white/[0.06] bg-ink-1000/50 p-2.5 font-mono text-[9.5px] leading-relaxed text-mist-400">
                    {JSON.stringify(item.payload, null, 2)}
                  </pre>
                  <div className="space-y-1.5 text-[9.5px]">
                    <div className="flex justify-between gap-2">
                      <span className="text-mist-600">timestamp</span>
                      <span className="mono text-mist-400">{dateTime(item.ts)}</span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-mist-600">tenant</span>
                      <span className="mono truncate text-mist-400">{item.tenant_id ?? "network"}</span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-mist-600">entity</span>
                      <span className="mono text-mist-400">{item.entity_type}</span>
                    </div>
                    <div className="border-t border-white/[0.06] pt-1.5">
                      <div className="text-mist-600">entry hash</div>
                      <div className="mono break-all text-[8.5px] text-mist-500">{item.hash}</div>
                    </div>
                    <div>
                      <div className="text-mist-600">previous hash</div>
                      <div className="mono break-all text-[8.5px] text-mist-600">{item.prev_hash}</div>
                    </div>
                    {data?.chain.valid && (
                      <div className="flex items-center gap-1.5 pt-1 text-[9px] text-mint">
                        <CheckCircle2 size={10} /> link verified
                      </div>
                    )}
                  </div>
                </div>
              </details>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
