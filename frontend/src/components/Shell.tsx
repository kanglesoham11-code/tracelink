import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  Activity,
  ArrowRight,
  BarChart3,
  ChevronDown,
  Command,
  Layers,
  LogOut,
  Menu,
  Plus,
  ScrollText,
  Search,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { ageLabel, initials, relativeTime, shortDate, statusLabel } from "../lib/format";
import { useApi } from "../lib/useApi";
import { useSession } from "../state/session";
import type { ExceptionItem } from "../types";
import { Kbd, Modal, SeverityDot, Spinner, TypeChip, useToast } from "./ui";

const NAV = [
  { to: "/", label: "Overview", icon: Activity, end: true },
  { to: "/queue", label: "Exception queue", icon: Layers },
  { to: "/evaluation", label: "Evaluation", icon: BarChart3 },
  { to: "/audit", label: "Audit trail", icon: ScrollText },
];

const TITLES: Record<string, { title: string; caption: string }> = {
  "/": { title: "Network overview", caption: "Live posture across your trading relationships" },
  "/queue": { title: "Exception queue", caption: "Deterministically detected, agent-prepared, human-decided" },
  "/evaluation": { title: "Evaluation", caption: "Measured quality, cost and safety of the resolution pipeline" },
  "/audit": { title: "Audit trail", caption: "Append-only, hash-chained record of every decision" },
};

function BrandMark({ size = 24 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" fill="none" aria-hidden>
      <path d="M14 1.8 25.2 8.4v11.2L14 26.2 2.8 19.6V8.4L14 1.8Z" stroke="#d7f26a" strokeWidth="1.1" opacity="0.85" />
      <path d="M14 7.2 20.4 11v6L14 20.8 7.6 17v-6L14 7.2Z" fill="rgba(215,242,106,0.06)" stroke="#d7f26a" strokeWidth="0.9" opacity="0.6" />
      <circle cx="14" cy="14" r="2.1" fill="#d7f26a" />
      <path d="M14 4.4v3.2M14 20.4v3.2" stroke="#d7f26a" strokeWidth="0.9" opacity="0.5" />
    </svg>
  );
}

export function Shell() {
  const { me, tenants, login, logout } = useSession();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [injectOpen, setInjectOpen] = useState(false);
  const health = useApi<{ llm_backend: string; version: string }>("/health");
  const location = useLocation();
  const navigate = useNavigate();

  const page = useMemo(() => {
    if (location.pathname.startsWith("/exceptions/")) {
      return { title: "Exception dossier", caption: "Evidence, agent reasoning and the pending decision" };
    }
    return TITLES[location.pathname] ?? TITLES["/"];
  }, [location.pathname]);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((value) => !value);
      }
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, []);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  if (!me) return null;

  const sidebar = (
    <div className="flex h-full w-[246px] shrink-0 flex-col border-r border-white/[0.06] bg-ink-900">
      <div className="flex h-[62px] items-center gap-2.5 px-4">
        <BrandMark />
        <div className="min-w-0">
          <div className="text-[13.5px] font-semibold tracking-[-0.015em] text-mist-50">Sentinel</div>
          <div className="mono text-[9px] uppercase tracking-[0.16em] text-mist-500">DSCSA network</div>
        </div>
        <span className="ml-auto rounded border border-signal/25 bg-signal/[0.07] px-1.5 py-[2px] font-mono text-[8.5px] font-medium uppercase tracking-[0.08em] text-signal">
          live
        </span>
      </div>

      <div className="px-3">
        <button
          className="group flex w-full items-center gap-2.5 rounded-lg border border-white/[0.07] bg-white/[0.025] px-3 py-2.5 text-left transition hover:border-white/[0.12] hover:bg-white/[0.04]"
          onClick={() => setSwitcherOpen(true)}
        >
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-white/10 bg-ink-800 text-[10px] font-semibold text-mist-200">
            {initials(me.name)}
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-[11.5px] font-medium text-mist-100">{me.name}</div>
            <div className="mono truncate text-[9.5px] tracking-[0.04em] text-mist-500">
              <span className="uppercase tracking-[0.08em]">{me.tenant_type}</span> · {me.gln.split(":").pop()}
            </div>
          </div>
          <ChevronDown size={12} className="text-mist-500 transition group-hover:text-mist-300" />
        </button>
      </div>

      <nav className="mt-5 flex flex-1 flex-col gap-0.5 px-3">
        <div className="eyebrow mb-1.5 px-2">Workspace</div>
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `group flex items-center gap-2.5 rounded-md px-2.5 py-[7px] text-[12px] transition ${
                isActive
                  ? "bg-white/[0.06] text-mist-50"
                  : "text-mist-400 hover:bg-white/[0.035] hover:text-mist-100"
              }`
            }
          >
            {({ isActive }) => (
              <>
                <item.icon size={14} strokeWidth={1.8} className={isActive ? "text-signal" : "text-mist-500"} />
                <span className="flex-1">{item.label}</span>
                {isActive && <span className="h-1 w-1 rounded-full bg-signal" />}
              </>
            )}
          </NavLink>
        ))}

        <div className="mt-5 rounded-lg border border-white/[0.06] bg-gradient-to-b from-white/[0.035] to-transparent p-3">
          <div className="flex items-center gap-1.5 text-[10.5px] font-medium text-mist-300">
            <ShieldCheck size={12} className="text-mint" />
            Guardrails active
          </div>
          <p className="mt-1.5 text-[10.5px] leading-relaxed text-mist-500">
            Deterministic policy checks sit between the agents and every regulated action.
          </p>
          <button
            className="mt-2.5 flex items-center gap-1 text-[10.5px] font-medium text-signal transition hover:gap-1.5"
            onClick={() => setInjectOpen(true)}
          >
            <Plus size={11} /> Inject live event
          </button>
        </div>
      </nav>

      <div className="border-t border-white/[0.06] p-3">
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-1.5">
            <span className="h-1.5 w-1.5 rounded-full bg-mint" />
            <span className="mono text-[9.5px] uppercase tracking-[0.08em] text-mist-500">
              {health.data?.llm_backend === "offline" ? "deterministic core" : health.data?.llm_backend ?? "core"}
            </span>
          </div>
          <span className="mono text-[9.5px] text-mist-600">v{health.data?.version ?? "1.0"}</span>
        </div>
        <div className="mt-2 flex items-center gap-2 rounded-md px-1 py-1">
          <div className="flex h-6 w-6 items-center justify-center rounded-full bg-ink-750 text-[9px] font-semibold text-mist-200">
            {initials(me.name)}
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-[10.5px] text-mist-300">{me.role.replace(/_/g, " ")}</div>
          </div>
          <button className="btn btn-ghost btn-sm !h-6 !px-1.5" onClick={logout} title="Sign out">
            <LogOut size={11} />
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex h-full min-h-0 bg-ink-950">
      <aside className="hidden lg:flex">{sidebar}</aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="absolute inset-0 bg-ink-1000/80" onClick={() => setMobileOpen(false)} />
          <div className="relative flex h-full">{sidebar}</div>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-[62px] shrink-0 items-center gap-3 border-b border-white/[0.06] bg-ink-950/90 px-4 backdrop-blur lg:px-7">
          <button className="btn btn-ghost btn-sm lg:hidden" onClick={() => setMobileOpen(true)}>
            <Menu size={16} />
          </button>
          <div className="min-w-0">
            <h1 className="truncate text-[14px] font-semibold tracking-[-0.015em] text-mist-50">{page.title}</h1>
            <p className="hidden truncate text-[10.5px] text-mist-500 sm:block">{page.caption}</p>
          </div>

          <div className="ml-auto flex items-center gap-2">
            <button
              className="group hidden h-8 w-[220px] items-center gap-2 rounded-md border border-white/[0.08] bg-white/[0.025] px-2.5 text-left transition hover:border-white/[0.14] md:flex"
              onClick={() => setPaletteOpen(true)}
            >
              <Search size={13} className="text-mist-500" />
              <span className="flex-1 text-[11.5px] text-mist-500">Search or jump to…</span>
              <Kbd>
                <Command size={9} />K
              </Kbd>
            </button>
            <button className="btn btn-secondary btn-sm h-8" onClick={() => setInjectOpen(true)}>
              <Sparkles size={12} className="text-signal" />
              <span className="hidden sm:inline">Simulate event</span>
            </button>
          </div>
        </header>

        <main className="min-h-0 flex-1 overflow-y-auto">
          <Outlet />
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <TenantSwitcher
        open={switcherOpen}
        onClose={() => setSwitcherOpen(false)}
        tenants={tenants}
        current={me.tenant_id}
        onSelect={async (tenantId) => {
          await login(tenantId);
          setSwitcherOpen(false);
          navigate("/");
          window.location.reload();
        }}
      />
      <InjectDialog open={injectOpen} onClose={() => setInjectOpen(false)} />
    </div>
  );
}

/* ------------------------------------------------------------------ palette */

function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ExceptionItem[]>([]);
  const [index, setIndex] = useState(0);
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setResults([]);
      setIndex(0);
      setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (query.trim().length < 2) {
      setResults([]);
      return;
    }
    const timer = setTimeout(async () => {
      try {
        const payload = await api.get<{ items: ExceptionItem[] }>(
          `/exceptions?q=${encodeURIComponent(query.trim())}&limit=6`,
        );
        setResults(payload.items);
        setIndex(0);
      } catch {
        setResults([]);
      }
    }, 180);
    return () => clearTimeout(timer);
  }, [query, open]);

  const navMatches = NAV.filter((item) => item.label.toLowerCase().includes(query.toLowerCase()));
  const flat = [
    ...navMatches.map((item) => ({ kind: "nav" as const, item })),
    ...results.map((item) => ({ kind: "exception" as const, item })),
  ];

  const go = (target: (typeof flat)[number]) => {
    onClose();
    if (target.kind === "nav") navigate(target.item.to);
    else navigate(`/exceptions/${target.item.id}`);
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Jump to"
      eyebrow="Command"
      width={560}
      footer={
        <div className="mr-auto flex items-center gap-3 text-[10px] text-mist-600">
          <span className="flex items-center gap-1">
            <Kbd>↑</Kbd>
            <Kbd>↓</Kbd> navigate
          </span>
          <span className="flex items-center gap-1">
            <Kbd>↵</Kbd> open
          </span>
          <span className="flex items-center gap-1">
            <Kbd>esc</Kbd> close
          </span>
        </div>
      }
    >
      <input
        ref={inputRef}
        className="field"
        placeholder="Search exceptions, shipment, PO…"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            setIndex((value) => Math.min(flat.length - 1, value + 1));
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setIndex((value) => Math.max(0, value - 1));
          } else if (event.key === "Enter" && flat[index]) {
            go(flat[index]);
          }
        }}
      />
      <div className="mt-3 max-h-[340px] overflow-y-auto">
        {flat.length === 0 && (
          <div className="px-2 py-6 text-center text-[11.5px] text-mist-600">
            {query.length >= 2 ? "No matching exceptions in your tenant scope" : "Type to search the network"}
          </div>
        )}
        {flat.map((entry, entryIndex) => (
          <button
            key={`${entry.kind}-${entry.kind === "nav" ? entry.item.to : entry.item.id}`}
            className={`flex w-full items-center gap-3 rounded-md px-2.5 py-2 text-left transition ${
              entryIndex === index ? "bg-white/[0.07]" : "hover:bg-white/[0.04]"
            }`}
            onMouseEnter={() => setIndex(entryIndex)}
            onClick={() => go(entry)}
          >
            {entry.kind === "nav" ? (
              <>
                <entry.item.icon size={14} className="text-mist-500" />
                <span className="text-[12px] text-mist-200">{entry.item.label}</span>
                <ArrowRight size={12} className="ml-auto text-mist-600" />
              </>
            ) : (
              <>
                <SeverityDot severity={entry.item.severity} />
                <span className="mono text-[10.5px] text-mist-400">{entry.item.id}</span>
                <span className="min-w-0 flex-1 truncate text-[12px] text-mist-200">{entry.item.summary}</span>
                <span className="mono text-[10px] text-mist-600">{entry.item.type}</span>
              </>
            )}
          </button>
        ))}
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ tenant switcher */

function TenantSwitcher({
  open,
  onClose,
  tenants,
  current,
  onSelect,
}: {
  open: boolean;
  onClose: () => void;
  tenants: { id: string; name: string; type: string; gln: string; shipment_count?: number }[];
  current: string;
  onSelect: (tenantId: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const groups = ["wholesaler", "manufacturer", "pharmacy"];
  const labels: Record<string, string> = {
    wholesaler: "Wholesaler · compliance operations",
    manufacturer: "Manufacturers · serialization leads",
    pharmacy: "Dispensers · pharmacy managers",
  };
  return (
    <Modal open={open} onClose={onClose} title="Switch trading partner" eyebrow="Tenant scope" width={540}>
      <p className="mb-4 text-[11.5px] leading-relaxed text-mist-500">
        The token carries one tenant. Every query, tool call and evidence check is scoped to it — switching
        partners is switching the entire permission boundary.
      </p>
      <div className="flex flex-col gap-4">
        {groups.map((group) => {
          const items = tenants.filter((tenant) => tenant.type === group);
          if (!items.length) return null;
          return (
            <div key={group}>
              <div className="eyebrow mb-1.5">{labels[group]}</div>
              <div className="grid gap-1">
                {items.map((tenant) => (
                  <button
                    key={tenant.id}
                    disabled={busy !== null}
                    className={`flex items-center gap-3 rounded-md border px-3 py-2 text-left transition ${
                      tenant.id === current
                        ? "border-signal/30 bg-signal/[0.05]"
                        : "border-transparent hover:border-white/10 hover:bg-white/[0.035]"
                    }`}
                    onClick={async () => {
                      setBusy(tenant.id);
                      try {
                        await onSelect(tenant.id);
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    <div className="flex h-7 w-7 items-center justify-center rounded-md border border-white/10 bg-ink-800 text-[9.5px] font-semibold text-mist-300">
                      {initials(tenant.name)}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[12px] text-mist-100">{tenant.name}</div>
                      <div className="mono text-[9.5px] text-mist-500">{tenant.gln}</div>
                    </div>
                    {tenant.id === current ? (
                      <span className="chip chip-signal">active</span>
                    ) : busy === tenant.id ? (
                      <Spinner />
                    ) : (
                      <span className="tnum text-[10px] text-mist-600">{tenant.shipment_count} shp</span>
                    )}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ inject */

const FAULTS = [
  { code: "E1", label: "Serial not commissioned" },
  { code: "E2", label: "Lot mismatch" },
  { code: "E3", label: "Expiry mismatch" },
  { code: "E4", label: "Aggregation mismatch" },
  { code: "E5", label: "Duplicate serial (suspect)" },
  { code: "E6", label: "Product without data" },
  { code: "E7", label: "Data without product" },
  { code: "E8", label: "Decommissioned serial (suspect)" },
  { code: "E9", label: "Wrong ship-to GLN" },
  { code: "E10", label: "Quantity variance" },
];

function InjectDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [fault, setFault] = useState("E4");
  const [ambiguous, setAmbiguous] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ shipment_id: string; injected_fault: string; exceptions: { id: string; type: string }[]; navigate_to: string | null } | null>(null);
  const { push } = useToast();
  const navigate = useNavigate();

  useEffect(() => {
    if (open) {
      setResult(null);
      setBusy(false);
    }
  }, [open]);

  const submit = async () => {
    setBusy(true);
    try {
      const payload = await api.post<typeof result>("/demo/inject", { fault, ambiguous });
      setResult(payload);
      push({
        title: "Event accepted and evaluated",
        body: payload?.exceptions.length
          ? `${payload.exceptions.length} exception${payload.exceptions.length > 1 ? "s" : ""} detected on ${payload.shipment_id}`
          : "No rule fired for this shipment",
        tone: payload?.exceptions.length ? "success" : "default",
      });
    } catch (error) {
      push({ title: "Injection failed", body: String(error), tone: "error" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Simulate a partner transmission"
      eyebrow="Live pipeline"
      width={520}
      footer={
        result ? (
          <>
            <button className="btn btn-secondary" onClick={onClose}>
              Close
            </button>
            {result.navigate_to && (
              <button
                className="btn btn-primary"
                onClick={() => {
                  onClose();
                  navigate(`/exceptions/${result.navigate_to}`);
                }}
              >
                Open exception <ArrowRight size={13} />
              </button>
            )}
          </>
        ) : (
          <>
            <button className="btn btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button className="btn btn-primary" onClick={submit} disabled={busy}>
              {busy ? <Spinner /> : <Sparkles size={13} />}
              {busy ? "Running pipeline…" : "Generate shipment"}
            </button>
          </>
        )
      }
    >
      {result ? (
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-[12px] text-mist-200">
            <span className="h-1.5 w-1.5 rounded-full bg-mint" />
            Detection and agent workflow completed for {result.shipment_id}
          </div>
          <div className="rounded-md border border-white/[0.07] bg-white/[0.02] p-3">
            <div className="eyebrow mb-2">Rules fired</div>
            {result.exceptions.length ? (
              result.exceptions.map((item) => (
                <div key={item.id} className="flex items-center gap-2 py-1">
                  <TypeChip type={item.type} />
                  <span className="mono text-[11px] text-mist-400">{item.id}</span>
                  <span className="ml-auto text-[10.5px] text-mist-500">
                    {item.type === "E5" || item.type === "E8" ? "suspect path" : "awaiting analyst"}
                  </span>
                </div>
              ))
            ) : (
              <div className="text-[11.5px] text-mist-500">No rule fired; records reconcile.</div>
            )}
          </div>
          <p className="text-[10.5px] leading-relaxed text-mist-600">
            This writes one shipment into the network and runs the same deterministic rules and agent tools as
            production ingestion.
          </p>
        </div>
      ) : (
        <div>
          <p className="mb-4 text-[11.5px] leading-relaxed text-mist-500">
            Choose a defect to inject. Sentinel commissions units, packs cases, ships, receives and transmits
            transaction information — then detects and investigates the consequence.
          </p>
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {FAULTS.map((item) => (
              <button
                key={item.code}
                className={`flex items-center gap-2 rounded-md border px-2.5 py-2 text-left transition ${
                  fault === item.code
                    ? "border-signal/35 bg-signal/[0.06]"
                    : "border-white/[0.07] hover:border-white/[0.13] hover:bg-white/[0.03]"
                }`}
                onClick={() => setFault(item.code)}
              >
                <span className="mono text-[10px] text-mist-400">{item.code}</span>
                <span className="text-[11px] leading-tight text-mist-200">{item.label}</span>
              </button>
            ))}
          </div>
          <label className="mt-4 flex cursor-pointer items-center gap-2.5 rounded-md border border-white/[0.07] px-3 py-2.5">
            <input
              type="checkbox"
              checked={ambiguous}
              onChange={(event) => setAmbiguous(event.target.checked)}
              className="h-3.5 w-3.5 accent-[#d7f26a]"
            />
            <span className="text-[11.5px] text-mist-300">Generate the ambiguous variant</span>
            <span className="ml-auto text-[10px] text-mist-600">tests agent judgement</span>
          </label>
        </div>
      )}
    </Modal>
  );
}

