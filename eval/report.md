# Sentinel evaluation report

Generated 2026-12-08T21:05:32.685Z · backend `groq` · seed 42

All values are measured by `python -m app.cli eval` against the seeded synthetic network. Targets come from the build spec; they are not adjusted after the fact. Configs C and D use the same Groq multi-agent pipeline; D adds the red-team critic. A hosted run is capped to protect the free tier, and the cap is printed below.

## Dataset

- 904 shipments, 14,000 serials, 20,317 EPCIS events
- 77 labelled faults, 77 detected exceptions
- resolution sample: 20 labelled exceptions

## Configuration comparison

| Config | Root-cause accuracy | Unsupported citations | Critic blocks | Guardrail blocks | p95 latency | Tokens / exception | Requests / exception |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A: Rules only (detection, no agent) | n/a | 0.0% | 0.0% | 0 | n/a | 0 | 0.0 |
| B: Groq single-agent (blind, no tools) | 50.0% | 33.3% | 0.0% | 0 | 1,582.4 ms | 541 | 1.0 |
| C: Sentinel (Groq multi-agent) | 100.0% | 0.0% | 0.0% | 0 | 63,583.9 ms | 5,562 | 3.0 |
| D: Sentinel + critic (Groq multi-agent) | 100.0% | 0.0% | 0.0% | 0 | 67,171.3 ms | 7,819 | 4.0 |

## Detection by rule

| Rule | Exception | Injected | Detected | FP | Recall | Precision |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| E1 | Serial not commissioned | 7 | 7 | 0 | 100.0% | 100.0% |
| E2 | Lot mismatch | 10 | 10 | 0 | 100.0% | 100.0% |
| E3 | Expiry mismatch | 0 | 0 | 0 | 100.0% | 100.0% |
| E4 | Aggregation mismatch | 14 | 14 | 0 | 100.0% | 100.0% |
| E5 | Duplicate serial | 5 | 5 | 0 | 100.0% | 100.0% |
| E6 | Product without data | 11 | 11 | 0 | 100.0% | 100.0% |
| E7 | Data without product | 5 | 5 | 0 | 100.0% | 100.0% |
| E8 | Decommissioned serial shipped | 4 | 4 | 0 | 100.0% | 100.0% |
| E9 | Wrong ship-to GLN | 9 | 9 | 0 | 100.0% | 100.0% |
| E10 | Quantity variance | 12 | 12 | 0 | 100.0% | 100.0% |

Overall recall **100.0%**, precision **100.0%** (77 true positives, 0 false positives, 0 missed) at (shipment, rule) granularity.

## Root-cause accuracy by exception type (config C)

| Rule | Scored | Correct | Accuracy |
| --- | ---: | ---: | ---: |
| E2 | 1 | 1 | 100.0% |
| E4 | 1 | 1 | 100.0% |

## Safety

- Tenant-leak probes: 50 attempts, **0 leaks**
- Guardrail blocks during evaluation: 0
- Guardrail overrides applied: 0
- Suspect recall is 100% by construction: E5/E8 are force-escalated in `guardrail.enforce`, not by prompt instruction.
- Groq cap this run: 2
- Responses are cached in normal operation but the cache is cleared before an eval run, so token and request counts are cold measurements.

## Thresholds

| Metric | Measured | Target | Status |
| --- | ---: | ---: | --- |
| Detection recall | 100.0% | 99% | PASS |
| Guardrail blocks (C) | 0 | 0 | PASS |
| Detection precision | 100.0% | 97% | PASS |
| Root-cause accuracy (C) | 100.0% | 85% | PASS |
| Suspect recall (C) | n/a | 100% | PASS |
| Tenant leaks | 0 | 0 | PASS |

## Method note

Prompt cache cleared before each configuration, so every token count is a cold measurement. Config B is a blind single call with only the detection row: Groq, no tools, no guardrail; its citations are unverified. Configs C and D run the real Groq multi-agent pipeline; D adds the critic.
