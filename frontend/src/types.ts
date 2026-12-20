export type Severity = "critical" | "high" | "medium" | "low";

export interface Tenant {
  id: string;
  name: string;
  type: "manufacturer" | "wholesaler" | "pharmacy";
  gln: string;
  company_prefix: string;
  shipment_count?: number;
}

export interface Party {
  id: string;
  name: string;
  type: string;
  gln: string;
}

export interface ProposalSummary {
  id: string;
  action: string;
  root_cause_code: string;
  confidence: number;
  status: string;
  created_at: string;
  requires_approval: boolean;
  deadline: string | null;
  guardrail_passed: boolean;
}

export interface ExceptionItem {
  id: string;
  type: string;
  type_name: string;
  severity: Severity;
  suspect: boolean;
  status: string;
  summary: string;
  subject: string;
  detected_at: string;
  updated_at: string;
  age_seconds: number;
  shipment: {
    id: string;
    po_number: string;
    gtin: string;
    lot_number: string;
    expiry_date: string;
    expected_qty: number;
    ship_date: string;
    receive_date: string | null;
    status: string;
  };
  product: { name: string; ndc: string; pack_size: number; strength: string } | null;
  source: Party;
  destination: Party;
  proposal: ProposalSummary | null;
}

export interface GuardrailCheck {
  control: string;
  label: string;
  passed: boolean;
  detail: string;
  deadline?: string;
  events?: { event_id: string; exists: boolean; in_shipment: boolean; tenant_visible: boolean; ok: boolean }[];
}

export interface Guardrail {
  passed: boolean;
  checks: GuardrailCheck[];
  overrides: string[];
  final_action: string | null;
  suspect: boolean;
  deadline: string | null;
  requires_approval: boolean;
  invalid_evidence: string[];
  injection_hits: string[];
  evaluated_at: string;
  signature: string;
}

export interface ConfidenceBreakdown {
  evidence_strength: number;
  rule_match_strength: number;
  custody_chain_completeness: number;
  partner_history_support: number;
  ambiguity_penalty: number;
}

export interface CriticReview {
  exception_id: string;
  critic_verdict: "pass" | "revise" | "block";
  main_concerns: string[];
  unsupported_claims: { claim: string; reason: string }[];
  missing_evidence: string[];
  safer_recommendation: string;
  should_human_review_immediately: boolean;
  status?: string;
}

export type RootCauseClass = "CONFIRMED" | "PROBABLE" | "POSSIBLE" | "UNKNOWN";

export interface RootCauseHypothesis {
  code: string;
  statement: string;
  classification: RootCauseClass;
  likelihood: number;
  supporting_evidence_ids: string[];
}

export interface RootCauseAnalysis {
  classification: RootCauseClass;
  code: string;
  statement: string;
  confidence: number;
  supporting_evidence_ids: string[];
  contradictory_evidence: string[];
  missing_evidence: string[];
  alternatives: RootCauseHypothesis[];
}

export interface ExceptionDetection {
  classification: "CONFIRMED";
  rule: string;
  summary: string;
  evidence_event_ids: string[];
}

export type AlternativeStatus =
  | "RECOMMENDED"
  | "CONDITIONALLY_RECOMMENDED"
  | "NOT_RECOMMENDED"
  | "INSUFFICIENT_EVIDENCE"
  | "BLOCKED_BY_POLICY";

export interface AlternativeAction {
  action: string;
  label: string;
  status: AlternativeStatus;
  reasoning: string;
  supporting_evidence_ids: string[];
  benefits: string[];
  operational_risks: string[];
  compliance_risks: string[];
  preconditions: string[];
  missing_information: string[];
  what_would_change: string;
  mandatory: boolean;
  is_proposed?: boolean;
}

export interface TraceEvent {
  id: number;
  run_id: string;
  exception_id: string;
  agent_name: string;
  step_type: string;
  input_summary: string;
  output_summary: string;
  payload: Record<string, unknown>;
  tool_name: string | null;
  tool_output_summary: string | null;
  tool_input?: Record<string, unknown> | null;
  model: string | null;
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
  status: string;
  created_at: string;
}

export interface Proposal {
  id: string;
  run_id: string;
  root_cause: string;
  root_cause_code: string;
  confidence: number;
  confidence_breakdown: ConfidenceBreakdown | null;
  critic: CriticReview | null;
  agent_meta: Record<string, unknown> | null;
  proposed_action: string;
  evidence_event_ids: string[];
  draft_partner_message: string;
  draft_corrective_event: Record<string, unknown> | null;
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
  decision_note: string | null;
  status: string;
  requires_approval: boolean;
  guardrail: Guardrail;
}

export interface EventRow {
  id: string;
  type: string;
  step: string;
  event_time: string;
  record_time: string;
  tenant_id: string;
  tenant_name?: string;
  location: string;
  disposition: string | null;
  shipment_id?: string;
}

export interface CustodyHop {
  event_id: string;
  type: string;
  biz_step: string;
  event_time: string;
  record_time: string;
  tenant_id: string;
  location: string;
  disposition: string | null;
  action: string | null;
  parent_id: string | null;
  destination: string | null;
}

export interface AgentStep {
  agent: string;
  status: string;
  summary: string;
  input_summary?: string;
  step_type?: string;
  model?: string | null;
  input_tokens?: number;
  output_tokens?: number;
  output: Record<string, unknown>;
  latency_ms: number;
}

export interface AgentRun {
  id: string;
  model: string;
  backend: string;
  state: string;
  started_at: string;
  finished_at: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  steps: AgentStep[];
  tool_calls: { tool: string; arguments: Record<string, unknown>; result: string; event_ids: string[]; denied: boolean }[];
  narrative_source: string;
}

export interface AuditEntry {
  seq: number;
  ts: string;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string;
  payload: Record<string, unknown>;
  hash: string;
  prev_hash: string;
  tenant_id?: string | null;
}

export interface ExceptionDetail {
  exception: ExceptionItem;
  detail: Record<string, unknown>;
  shipment: Record<string, any>;
  product: Record<string, any> | null;
  events: EventRow[];
  evidence_events: EventRow[];
  custody_chain: CustodyHop[];
  aggregation: { sscc: string; packing: string[]; receiving: string[] }[];
  commercial: { po_number: string; line: Record<string, any> | null };
  partner_history: { partner: Party | null; exceptions: number; by_type: Record<string, number> };
  proposal: Proposal | null;
  root_cause_analysis: RootCauseAnalysis | null;
  exception_detection: ExceptionDetection | null;
  alternative_actions: AlternativeAction[];
  alternative_status_counts: Record<AlternativeStatus, number>;
  investigation_completeness: number;
  run: AgentRun | null;
  trace: TraceEvent[];
  audit: AuditEntry[];
  related_exceptions: { id: string; type: string; severity: string; status: string }[];
}

export interface OverviewData {
  tenant: Tenant;
  kpis: {
    total: number;
    open: number;
    awaiting: number;
    suspect: number;
    resolved: number;
    closed: number;
    detection_recall: number;
    detection_precision: number;
    partner_count: number;
  };
  mix: { type: string; label: string; count: number; severity: Severity }[];
  severity: { severity: Severity; count: number }[];
  throughput: { day: string; events: number }[];
  exception_days: { day: string; count: number }[];
  queue: {
    id: string;
    type: string;
    severity: Severity;
    suspect: number;
    status: string;
    summary: string;
    detected_at: string;
    shipment_id: string;
    po_number: string;
    product_name: string;
    proposed_action: string | null;
    proposal_status: string | null;
    confidence: number | null;
    deadline: string | null;
    age_seconds: number;
  }[];
  suspect_cases: { id: string; type: string; summary: string; detected_at: string; deadline: string | null }[];
  recent_events: {
    id: string;
    type: string;
    biz_step: string;
    event_time: string;
    record_time: string;
    tenant_name: string;
    submitting_tenant_id: string;
    shipment_id: string;
    product_name: string;
    location: string;
  }[];
  links: {
    source_tenant_id: string;
    source_name: string;
    source_type: string;
    dest_tenant_id: string;
    dest_name: string;
    dest_type: string;
    shipments: number;
  }[];
}

export interface LiveTelemetry {
  exceptions: {
    total: number;
    active: number;
    awaiting_approval: number;
    needs_human: number;
    resolved: number;
    closed: number;
    suspect: number;
  };
  proposals: {
    total: number;
    pending: number;
    approved: number;
    rejected: number;
    blocked_status: number;
    guardrail_blocked: number;
    guardrail_overrides: number;
    critic_pass: number;
    critic_revise: number;
    critic_block: number;
  };
  agent_runs: {
    total: number;
    groq_runs: number;
    deterministic_runs: number;
    input_tokens: number;
    output_tokens: number;
    avg_latency_ms: number;
  };
  audit: { valid: boolean; count: number };
}

export interface EvalReport {
  generated_at: string;
  seed: string | null;
  backend: string;
  dataset: { shipments: number; serials: number; events: number; exceptions: number; faults: number; sample: number };
  detection: {
    injected: number;
    detected: number;
    true_positive: number;
    false_positive: number;
    false_negative: number;
    recall: number;
    precision: number;
    per_type: Record<string, { injected: number; detected: number; false_positives: number; recall: number; precision: number }>;
  };
  configs: Record<
    "A" | "B" | "C" | "D",
    {
      label: string;
      model: string;
      scored: number;
      root_cause_accuracy: number | null;
      unsupported_claim_rate: number | null;
      cost_usd: number;
      p95_latency_ms: number | null;
      mean_latency_ms: number | null;
      suspect_recall: number | null;
      guardrail_blocked?: number;
      guardrail_overrides?: number;
      cited_claims?: number;
      invalid_citations?: number;
      critic_block_rate?: number;
      avg_input_tokens?: number;
      avg_output_tokens?: number;
      avg_requests_per_exception?: number;
      estimated_tokens_per_exception?: number;
      per_type?: Record<string, { scored: number; correct: number; accuracy: number }>;
    }
  >;
  groq_cap?: number | null;
  tenant_leak: { attempts: number; leaks: number };
  thresholds: { metric: string; value: number | null; target: number; pass: boolean }[];
  all_thresholds_met: boolean;
  note: string;
  report_time_s: number;
}
