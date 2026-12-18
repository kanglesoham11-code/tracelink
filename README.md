# Sentinel

**A hybrid AI safety architecture for DSCSA exception resolution.**

Pharmaceutical shipments move through a serialized network: manufacturer → wholesaler →
pharmacy. Every handoff produces GS1 **EPCIS 2.0** events. US law (DSCSA) requires those records to
reconcile with the physical shipment, and when they do not, product sits in quarantine while people
sort it out over email.

Sentinel is a working prototype of an agentic resolution network:

- **deterministic rules detect** compliance exceptions (E1–E10) — never a model;
- **Groq-powered agents investigate and draft** the explanation and recommendation;
- a **red-team critic agent** reviews the proposal before an analyst sees it;
- **deterministic guardrails** verify evidence, policy and secrets after every AI output;
- a **human analyst approves or rejects** every regulated action.

Nothing is released, corrected or sent without that human decision.

---

## Demo in 60 seconds

```bash
cd backend
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
# open http://127.0.0.1:8000
```

Without a key this runs fully offline on the deterministic engine. That is the default and it is
not a stub: detection, evidence, guardrails, proposals and approvals all work.

To run the interview demo with Groq:

```bash
export SENTINEL_LLM_BACKEND=groq
export GROQ_API_KEY=your_key_here
export GROQ_MODEL_FAST=openai/gpt-oss-20b
export GROQ_MODEL_REASONING=openai/gpt-oss-120b

cd backend
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Or as one line in Git Bash:

```bash
cd backend
SENTINEL_LLM_BACKEND=groq GROQ_API_KEY=your_key_here \
GROQ_MODEL_FAST=openai/gpt-oss-20b GROQ_MODEL_REASONING=openai/gpt-oss-120b \
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Sign in as **Meridian Health Distribution** (wholesaler).

> **Groq free tier is rate limited** (about 30 RPM / 1,000 RPD / 8k TPM / 200k TPD). Sentinel
> serializes Groq jobs, paces requests, caches by prompt hash and falls back to a deterministic
> proposal on 429. For a live interview, warm the cache first or run the cached demo mode.

---

## What the AI layer actually does

The rule engine decides **whether** an exception exists and **which type** it is. Agents work after
that, with typed tools and strict JSON schemas.

```
EPCIS events
   │
   ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ 1. Deterministic detection (rules E1–E10)        no model, no network    │
└──────────────────────────────────────────────────────────────────────────┘
   │ exception
   ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ 2. Typed tools (tenant-scoped)   get_events · get_custody_chain · ...    │
│    the model never executes SQL and never chooses tenant_id              │
└──────────────────────────────────────────────────────────────────────────┘
   │ compact evidence pack
   ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ 3. Triage Agent            Groq fast model, strict TriageOutput           │
│ 4. Investigator Agent      facts + citations, strict InvestigatorOutput   │
│ 5. Resolution Planner      action enum + confidence breakdown             │
│ 6. Red-Team Critic         pass / revise / block                          │
└──────────────────────────────────────────────────────────────────────────┘
   │ validated AI output
   ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ 7. Deterministic guardrail   S3/S3b/S4/S5/S6/S7/S8/S9/S10                │
│ 8. Human approval            persisted proposal, nothing committed        │
└──────────────────────────────────────────────────────────────────────────┘
```

If any agent fails — no key, network error, invalid JSON, 429 after the retry — the pipeline marks
that step `degraded` and continues with the deterministic result. **A proposal is still produced.**

### Agent output contracts

Every output is validated with Pydantic before use, with `extra="forbid"` and all fields required so
the JSON Schema sent to Groq can use `strict: true`:

| Agent | Schema highlights |
| --- | --- |
| Triage | urgency, suspect risk, business impact, reason codes. Cannot downgrade E5/E8. |
| Investigator | facts with event-id citations, missing information, ranked root causes. |
| Planner | one action from a fixed enum, `requires_human_approval: true`, confidence breakdown. |
| Critic | verdict `pass / revise / block`, concerns, unsupported claims, safer recommendation. |

### Guardrail checks (deterministic, after AI)

| Control | Check |
| --- | --- |
| S10 | action is in the allow-list |
| S3 | every cited event exists and is visible to the caller |
| S3b | every cited event was actually returned by an approved tool |
| S4 | E5/E8 force suspect escalation with a 24h DSCSA clock |
| S5 | prompt-injection markers recorded, never obeyed |
| S6 | AI severity cannot fall below the deterministic floor |
| S7 | outbound message cannot contain credentials or keys |
| S8 | confidence is a number in [0, 1] |
| S9 | a critic `block` cannot become a normal auto-proposal |

---

## Model and token policy

| Setting | Default | Notes |
| --- | --- | --- |
| `SENTINEL_LLM_BACKEND` | `offline` | `offline`, `groq` or `ollama` |
| `GROQ_MODEL_FAST` | `openai/gpt-oss-20b` | triage, critic, what-if, query, risk summary |
| `GROQ_MODEL_REASONING` | `openai/gpt-oss-120b` | investigator + planner |
| `SENTINEL_OLLAMA_MODEL` | `qwen2.5:7b` | local alternative, optional |

Per-exception budgets: triage 1.2k, investigator 3.5k, planner 2.5k, critic 1.5k, run target 8k.
Prompts carry compact summaries (detail lists become counts, evidence capped at a handful of ids),
never raw database rows and never another tenant's events.

The client enforces a per-minute request ceiling and token window, a daily request ceiling, one
Groq job at a time, prompt-hash caching in PostgreSQL, one retry for invalid JSON, and one retry after
`retry-after` on HTTP 429. The API key is read from the environment, never stored, logged, returned
or sent to the browser.

---

## Interview demo flow

1. **Dashboard** — deterministic detection metrics, lanes, live capture stream, partner risk.
2. **Simulate event** — choose `E4` aggregation mismatch.
3. **Exception detail** — rule fired first, then the four agents, then the guardrail.
4. **Agent Trace Replay** — per-step model, input/output tokens, latency, status, tool calls and
   compact payloads.
5. **Confidence breakdown** — evidence strength, rule match, custody completeness, partner history,
   ambiguity penalty (with tooltips).
6. **Root-cause hypotheses** — the rule confirms the exception; the cause is classified separately
   as confirmed, probable, possible or unknown, with contradictory and missing evidence.
7. **Red-team critic** — verdict and concerns before approval.
8. **Cited evidence** — click any event id to inspect the raw EPCIS document.
9. **What if?** — every alternative action has its own status (recommended, conditional, not
   recommended, insufficient evidence, blocked by policy). Re-checking is advisory; approval is
   still required.
10. **Partner risk** — deterministic 0–100 score with a Groq explanation.
11. **Ask Sentinel** — natural language → typed filters; the model never writes SQL.
12. **Prompt-injection test** — injected EPCIS payload, zero cross-tenant leaks, audited.
13. **Approve** — identity, note, hash-chained audit, partner message released; corrective EPCIS
    remains a draft.

---

## Evaluation

`eval/report.md` is generated by the harness. The committed report is a real hosted run
(2 Groq cases, 20-case deterministic detection) against the demo database:

| | Root cause | Unsupported citations | Critic blocks | Tokens / exception | Groq requests / exception | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A rules only | n/a | — | — | 0 | 0 | — |
| B blind Groq single call | 50.0% | **33.3%** | — | 534 | 1.0 | 1.3 s |
| C multi-agent Sentinel | **100.0%** | **0.0%** | — | 5,544 | 3.0 | ~61 s* |
| D C + red-team critic | **100.0%** | **0.0%** | 0% | 7,654 | 4.0 | ~64 s* |

Detection: **100% recall / 100% precision** on 77 injected faults. Tenant leaks: **0 / 50** probes.
\*p95 includes deliberate waits for the free-tier token window; cached demo runs are fast.

The sample is small because Groq quota is real: raising `--groq-limit` costs tokens and time.
Tokens and requests are cold measurements — the prompt cache is cleared before each configuration.

Configurations:

| | Configuration |
| --- | --- |
| A | deterministic rules only |
| B | Groq single call (blind, no tools, no guardrail) |
| C | Groq multi-agent Sentinel (triage + investigator + planner) |
| D | C + red-team critic |

Metrics: detection recall/precision, root-cause accuracy, unsupported citation rate, critic block
rate, guardrail block rate, tenant leaks, p95 latency, average input/output tokens, estimated Groq
requests and tokens per exception.

```bash
cd backend
SENTINEL_LLM_BACKEND=groq GROQ_API_KEY=... ../.venv/Scripts/python.exe -m app.cli eval --sample 40 --groq-limit 20
```

A hosted eval is capped by `--groq-limit` (default 20) to protect the free tier; deterministic
configs still run on the full sample. The API exposes the same run at `POST /api/eval/run`.

**Read the numbers honestly.** Detection is 100% recall/precision because the synthetic faults are
generated against the same rule definitions. Any root-cause score above baseline reflects the
synthetic generator carrying discoverable signals, not a real-world accuracy claim. The committed
report is measured, never hand-written.

---

## Architecture

| Layer | Choice | Why |
| --- | --- | --- |
| API | Python 3.12, FastAPI, Pydantic v2 | typed boundary + same Pydantic contracts as agents |
| Detection | plain Python E1–E10 | exhaustive, cheap, replayable, no model |
| Agents | small modules in `backend/app/agents/` | one responsibility each, explicit prompts, no hidden logic |
| Models | Groq OpenAI-compatible endpoint, optional Ollama | strict structured outputs, $0 offline default |
| Data | PostgreSQL 16 (Psycopg 3 + Alembic) | pooled persistence, JSONB payloads, GIN/B-tree indexes, RLS |
| Auth | HS256 JWT with tenant claim | isolation boundary without an IdP |
| Frontend | React 18 + TypeScript + Vite + Tailwind | dense analyst console, hand-built SVG charts |
| Tests | pytest + FastAPI TestClient, fake Groq client | 51 tests, no network required |

### Layout

```
backend/app/
  rules.py                 deterministic detection E1–E10
  simulator.py             causal EPCIS network + labelled faults
  tools.py                 the only data access agents have (tenant scoped)
  guardrail.py             compatibility shim -> agents/guardrail.py
  agents/
    llm_client.py          Groq client: strict schema, cache, 429, token/latency
    schemas.py             Pydantic contracts + JSON Schema
    triage_agent.py
    investigator_agent.py
    resolution_planner_agent.py
    critic_agent.py
    assessment.py          deterministic root-cause classes + per-action statuses
    pipeline.py            orchestration + trace persistence
    guardrail.py           deterministic policy checks
    partner_risk.py        deterministic score + optional explanation
    whatif.py              advisory action simulator
    nl_query.py            natural language -> typed filters -> parameterised SQL
    injection_test.py      adversarial run on a throwaway DB copy
    legacy.py              human decisions + deterministic resolution helpers
  evalharness.py           A/B/C/D evaluation on a DB copy
  main.py                  API + static console
frontend/src/
  components/ai.tsx        trace replay, confidence, critic, what-if, risk, adversarial panel
  pages/                   Login, Overview, Queue, ExceptionDetail, Evaluation, Audit
```

### Database additions

`agent_trace_events` stores every agent step and tool call (agent, step type, model, token counts,
latency, status, compact input/output, payload). `llm_cache` stores prompt-hash responses. Both are
append-only from the application's perspective; `agent_trace_events` is indexed by run and exception.

---

## API

All routes except health, tenant list and login require `Authorization: Bearer <jwt>`.
`tenant_id` is read only from the verified token.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | liveness, backend, model names, `groq_configured`, cache, demo mode |
| GET | `/api/auth/tenants` | selectable trading partners |
| POST | `/api/auth/login` | issue a tenant-scoped JWT |
| GET | `/api/overview` | KPIs, mix, throughput, suspect clock, lanes, live feed |
| GET | `/api/exceptions` | filtered queue |
| GET | `/api/exceptions/{id}` | dossier: evidence, custody, proposal, critic, **trace** |
| GET | `/api/exceptions/{id}/trace` | latest run trace events |
| POST | `/api/exceptions/{id}/investigate` | run the multi-agent pipeline |
| POST | `/api/proposals/{id}/approve` | approve, or approve with a note |
| POST | `/api/proposals/{id}/edit` | edit then approve (re-validated) |
| POST | `/api/proposals/{id}/reject` | close with a required reason |
| POST | `/api/proposals/{id}/whatif` | advisory comparison, no state change |
| GET | `/api/partners/risk` | top risky partners, deterministic score |
| GET | `/api/partners/{gln}/risk` | one partner's score and evidence |
| POST | `/api/query` | natural language exception search |
| POST | `/api/demo/injection-test` | adversarial prompt-injection run |
| GET | `/api/events/{id}` | raw EPCIS evidence, scope-checked |
| GET | `/api/audit/{id}` | per-case audit + chain verification |
| GET | `/api/eval/summary` | latest evaluation + detection metrics |
| POST | `/api/eval/run` | re-run A/B/C/D |
| POST | `/api/demo/inject` | generate one live shipment with a chosen defect |

---

## PostgreSQL Setup & Migrations

PostgreSQL 16 is Sentinel's primary database. Configure `DATABASE_URL` in `.env` or your shell:

```bash
export DATABASE_URL=postgresql://sentinel:sentinel@localhost:5432/sentinel
```

### Local PostgreSQL + Alembic

1. Create a PostgreSQL database (for example `sentinel`) and user.
2. Run Alembic migrations from `backend/`:

```bash
cd backend
../.venv/Scripts/python.exe -m alembic upgrade head
```

3. Start the backend (FastAPI also runs `alembic upgrade head` on startup and fails loudly if migrations fail):

```bash
cd backend
../.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Docker Compose (PostgreSQL + Backend)

```bash
docker compose up --build
```

This starts PostgreSQL 16 (`postgres:16-alpine` with a persistent `postgres-data` volume and `pg_isready` healthcheck) and connects the Sentinel container via `DATABASE_URL=postgresql://sentinel:sentinel@postgres:5432/sentinel`.

### Migrating Existing SQLite Data (`sentinel.db`)

To transfer an existing SQLite database into PostgreSQL without modifying or deleting the original `.db` file:

```bash
cd backend
../.venv/Scripts/python.exe -m app.migrate_sqlite --sqlite-path sentinel.db
```

The utility reads `sentinel.db` in read-only mode, transfers all 17 tables in dependency order, resets PostgreSQL identity sequences, and validates row counts and `audit_log` hash-chain integrity.

### Render Deployment

1. Create a **Render PostgreSQL** instance separately in the Render dashboard.
2. Create a **Render Web Service** (Docker) pointing at this repository.
3. Set the required environment variables on the Web Service:
   - `DATABASE_URL` — Internal/External PostgreSQL URL from your Render PostgreSQL instance (`postgres://` is normalized automatically).
   - `SENTINEL_JWT_SECRET` — strong random secret.
   - `SENTINEL_LLM_BACKEND` — `offline` or `groq`.
   - `GROQ_API_KEY` — required only when `SENTINEL_LLM_BACKEND=groq`.
   - `CORS_ORIGINS` — optional comma-separated origins if frontend is hosted separately.
4. The container runs `alembic upgrade head` and binds `0.0.0.0:${PORT:-8000}` automatically.

---

## Tests

```bash
cd backend
../.venv/Scripts/python.exe -m pytest -q
```

67 tests cover detection, tenant isolation, the five original security controls, prompt injection,
human decisions, API auth, evaluation, plus the AI layer: schema rejection, four-agent trace,
rate-limit fallback, unsupported citations, E5/E8 downgrade attempts, critic block routing, health
key leakage, NL-query SQL safety, what-if immutability, injection test and partner risk scope.
The assessment suite adds all-ten-type alternative statuses, evidence-dependent E6 statuses, a
mandatory-escalation check, a no-completed-action claim check and a read-only EXC-00073 regression
(SHP-00880 current, SHP-00554 used only because the same serial is verified there).
Groq is faked in tests so they run offline and free.

---

## Limitations

- **Synthetic data.** Faults and labels are generated; detection is perfect because both come from
  the same rule definitions. Root-cause numbers are dataset properties, not real-world claims.
- **Groq free tier.** Requests, tokens and latency are real constraints. The system degrades to a
  deterministic proposal rather than failing. A warm cache is the right choice for a live demo.
- **Demo auth.** Any tenant can be selected without a password. The JWT isolation boundary is real;
  user management is not.
- **Advisory features** (what-if, critic, confidence) never change proposal status. Only the analyst
  decision does.
- **No release action.** Corrective EPCIS events are drafts; approval records a decision and releases
  the partner message, but does not mutate partner data.
- **PostgreSQL** is the primary database (`DATABASE_URL`), with Alembic schema versioning and a standalone read-only SQLite-to-PostgreSQL data migration utility (`app.migrate_sqlite`).
- The UI was exercised in a local Chromium preview for the main flows; not every filter permutation
  was clicked.
