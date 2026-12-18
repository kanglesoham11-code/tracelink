import { useEffect, useMemo, useState } from "react";
import { Navigate } from "react-router-dom";
import { ArrowRight, Fingerprint, Lock, Network, ShieldCheck } from "lucide-react";
import { useSession } from "../state/session";
import { Spinner } from "../components/ui";
import { initials } from "../lib/format";

function BrandMark({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" fill="none" aria-hidden>
      <path d="M14 1.8 25.2 8.4v11.2L14 26.2 2.8 19.6V8.4L14 1.8Z" stroke="#d7f26a" strokeWidth="1.1" opacity="0.9" />
      <path d="M14 7.2 20.4 11v6L14 20.8 7.6 17v-6L14 7.2Z" fill="rgba(215,242,106,0.05)" stroke="#d7f26a" strokeWidth="0.9" opacity="0.55" />
      <circle cx="14" cy="14" r="2.1" fill="#d7f26a" />
    </svg>
  );
}

export function Login() {
  const { me, tenants, login, loading, refreshTenants } = useSession();
  const [selected, setSelected] = useState("tn-meridian");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (tenants.length > 0 && !tenants.some((t) => t.id === selected)) {
      setSelected(tenants[0].id);
    }
  }, [tenants, selected]);

  const groups = useMemo(
    () => [
      { key: "wholesaler", label: "Wholesaler", hint: "compliance operations" },
      { key: "manufacturer", label: "Manufacturers", hint: "serialization leads" },
      { key: "pharmacy", label: "Dispensers", hint: "pharmacy managers" },
    ],
    [],
  );

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center bg-ink-950">
        <div className="flex items-center gap-2 text-[12px] text-mist-500">
          <Spinner /> Establishing session…
        </div>
      </div>
    );
  }
  if (me) return <Navigate to="/" replace />;

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await login(selected);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to sign in");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative flex min-h-full flex-col bg-ink-950 lg:flex-row">
      <div className="relative hidden flex-1 flex-col justify-between overflow-hidden border-r border-white/[0.06] px-12 py-11 lg:flex xl:px-16">
        <div className="grid-etch pointer-events-none absolute inset-0 opacity-40" />
        <div
          className="pointer-events-none absolute -left-40 top-1/3 h-[520px] w-[520px] rounded-full opacity-30 blur-[100px]"
          style={{ background: "radial-gradient(circle, rgba(215,242,106,0.16), transparent 65%)" }}
        />
        <div className="relative">
          <div className="flex items-center gap-3">
            <BrandMark />
            <div>
              <div className="text-[15px] font-semibold tracking-[-0.02em] text-mist-50">Sentinel</div>
              <div className="mono text-[9px] uppercase tracking-[0.2em] text-mist-500">
                agentic DSCSA network
              </div>
            </div>
          </div>
        </div>

        <div className="relative max-w-[560px]">
          <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3 py-1">
            <span className="h-1.5 w-1.5 rounded-full bg-signal" />
            <span className="mono text-[9.5px] uppercase tracking-[0.12em] text-mist-300">
              GS1 EPCIS 2.0 · DSCSA
            </span>
          </div>
          <h1 className="text-[44px] font-semibold leading-[1.04] tracking-[-0.035em] text-mist-50 xl:text-[52px]">
            Compliance work,
            <br />
            with the machine
            <br />
            <span className="text-signal">kept in the loop.</span>
          </h1>
          <p className="mt-6 max-w-[440px] text-[13.5px] leading-[1.75] text-mist-400">
            Serialized product moves between partners. The records disagree. Sentinel detects every rule-defined
            exception deterministically, investigates the custody chain with typed tools, and puts a proposal in
            front of you — with evidence you can audit.
          </p>

          <div className="mt-9 grid max-w-[480px] grid-cols-2 gap-x-8 gap-y-4">
            {[
              { icon: Network, title: "10 partner network", body: "3 manufacturers · 1 wholesaler · 6 pharmacies" },
              { icon: ShieldCheck, title: "Guardrail, not prompt", body: "suspect product is escalated in code" },
              { icon: Fingerprint, title: "Tenant-scoped tools", body: "the token defines the data boundary" },
              { icon: Lock, title: "Human approval", body: "nothing regulated commits on its own" },
            ].map((item) => (
              <div key={item.title} className="flex gap-2.5">
                <item.icon size={14} className="mt-0.5 shrink-0 text-mist-500" />
                <div>
                  <div className="text-[11.5px] font-medium text-mist-200">{item.title}</div>
                  <div className="mt-0.5 text-[10.5px] leading-relaxed text-mist-600">{item.body}</div>
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="relative flex items-center gap-5 text-[10px] text-mist-600">
          <span className="mono">synthetic network · no PHI</span>
          <span className="h-3 w-px bg-white/10" />
          <span className="mono">evaluation measured, not claimed</span>
          <span className="h-3 w-px bg-white/10" />
          <span className="mono">$0 stack</span>
        </div>
      </div>

      <div className="flex w-full flex-col overflow-y-auto px-6 py-10 lg:w-[480px] lg:shrink-0 lg:px-10">
        <div className="mx-auto my-auto w-full max-w-[380px]">
          <div className="mb-6 flex items-center gap-3 lg:hidden">
            <BrandMark size={26} />
            <span className="text-[14px] font-semibold text-mist-50">Sentinel</span>
          </div>

          <div className="eyebrow">Restricted console</div>
          <h2 className="mt-1.5 text-[22px] font-semibold tracking-[-0.025em] text-mist-50">Select your partner</h2>
          <p className="mt-2 text-[11.5px] leading-relaxed text-mist-500">
            Each session is bound to one trading partner. Data from other partners does not exist inside that
            boundary.
          </p>

          <div className="mt-7 flex flex-col gap-5">
            {groups.map((group) => {
              const items = tenants.filter((tenant) => tenant.type === group.key);
              if (!items.length) return null;
              return (
                <div key={group.key}>
                  <div className="mb-2 flex items-baseline justify-between">
                    <span className="eyebrow">{group.label}</span>
                    <span className="text-[9.5px] text-mist-600">{group.hint}</span>
                  </div>
                  <div className="flex flex-col gap-1">
                    {items.map((tenant) => (
                      <button
                        key={tenant.id}
                        className={`flex items-center gap-3 rounded-md border px-3 py-2.5 text-left transition ${
                          selected === tenant.id
                            ? "border-signal/35 bg-signal/[0.055]"
                            : "border-white/[0.06] bg-white/[0.015] hover:border-white/[0.12] hover:bg-white/[0.03]"
                        }`}
                        onClick={() => setSelected(tenant.id)}
                      >
                        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-white/10 bg-ink-800 text-[9.5px] font-semibold text-mist-300">
                          {initials(tenant.name)}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-[12px] text-mist-100">{tenant.name}</div>
                          <div className="mono text-[9px] tracking-[0.02em] text-mist-600">{tenant.gln}</div>
                        </div>
                        <span
                          className={`h-3 w-3 shrink-0 rounded-full border ${
                            selected === tenant.id ? "border-signal bg-signal" : "border-white/15"
                          }`}
                        />
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>

          {tenants.length === 0 && (
            <div className="mt-6 rounded-md border border-white/10 bg-white/[0.02] p-3 text-[11.5px] text-mist-400">
              Unable to load trading partners from the backend. The server may still be starting up.
              <button
                type="button"
                className="ml-2 text-signal underline underline-offset-2"
                onClick={() => void refreshTenants()}
              >
                Retry
              </button>
            </div>
          )}

          {error && <div className="mt-4 text-[11px] text-crimson">{error}</div>}

          <button className="btn btn-primary mt-7 h-10 w-full" onClick={submit} disabled={busy || tenants.length === 0}>
            {busy ? <Spinner /> : null}
            Enter console
            {!busy && <ArrowRight size={14} />}
          </button>
          <p className="mt-3 text-center text-[10px] leading-relaxed text-mist-600">
            Demo authentication — no password. Tokens are signed JWTs with a single tenant claim.
          </p>
        </div>
      </div>
    </div>
  );
}
