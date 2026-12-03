# Lab 2a — Morpheus Lite Agentic SOC

**Students:** Gilad Kogan and Shahar Sidon

## Overview

In this lab, we run Morpheus Lite Agentic SOC to dive in the work of an Analyst inspecting alerts.

The goal is to check how an analyst should evaluate an AI-generated security alert, check the supporting evidence, and retain human authority over any response, before a human labeled decision can be made.

![Morpheus Lite Overview](Screenshots/morpheus_lite_laboratory_overview.png)

## Environment

The dashboard screenshot shows **107 cases**, **7 high risk**, **7 pending human review**, and **0 Meta-AI escalations**.

![Dashboard](Screenshots/Morpheus_Lite_Agentic_SOC_Dashboard/Dashboard.jpg)

We choose to focus on `alert-0-463` case record.

![Alert-0-463](Screenshots/Morpheus_Lite_Agentic_SOC_Dashboard/Human_Decision_Queue.jpg)

XAI provider for this case: `deterministic` (shown in the case explanation record).

![XAI](Screenshots/Morpheus_Lite_Agentic_SOC_Dashboard/XAI_RAI_META-AI_Report.jpg)


## Case record — `alert-0-463`

| Field | Observation |
|---|---|
| `alert_id` | `alert-0-463` |
| `correlation_id` | `20c82b9b-9856-416b-9f03-9adab24dda54` |
| Event type | `privilege_escalation` |
| User / host | `svc-backup` / `vpn-gw` |
| Source IP / country | `45.155.205.12` / `RU` |
| XAI (inference) provider | `deterministic` |
| RAI approval required | `true` |
| Failed logins | `11` |
| Generator label | `suspicious` — a field in the synthetic event, not independent confirmation |
| Risk score / severity | `100` / high; the guide’s high-risk threshold is 85 |
| Feature flags | `risky_country: 1`; `suspicious_event_type: 1` |
| Current human decision | `pending` -> `request_more_evidence` |

The dashboard’s All Cases row and the Human Decision Queue both show **`alert-0-463`**, risk 100, `privilege_escalation`, and host `vpn-gw`.

![Investigation](Screenshots/Redpanda_Console/agent_investigations_detailed.jpg)

## Redpanda trace and identifier check

- `alert_id` identifies the detector alert selected in the dashboard.
- `correlation_id` links that alert to its original telemetry event.
- The raw-log screenshot and the bundled investigation record show the same `correlation_id` and source `event_id`, so the telemetry-to-case link is supported.

| Topic | Evidence visible for this case | Link / verification |
|---|---|---|
| `raw.logs` | Source event ID, correlation ID, timestamp, user, host, IP, event type, and activity fields | Checked; IDs and event values match the bundled case |
| `agent.investigations` | Bundled alert, Threat Hunter findings, RAI, XAI, Meta-AI, and status | Checked; includes `alert-0-463`, the matching correlation ID, and `awaiting_human_decision` |
| `agent.explanations` | XAI explanation and metadata for `alert-0-463` | Checked; provider `deterministic`, model `rule-based-explainer`, and seven evidence items are visible |
| `audit.rai` | RAI fields are visible, but the standalone record has no alert or correlation ID | Fields match the RAI result in the case bundle; the standalone message cannot identify this case by itself |
| `agent.meta_ai` | Meta-AI fields are visible, but the standalone record has no alert or correlation ID | Fields match the Meta-AI result in the case bundle; the standalone message cannot identify this case by itself |

**Evidence verification record**

| Source | Checked? | Assessment |
|---|---|---|
| Original telemetry | Yes | Supports that the synthetic event contains multiple high-risk indicators; it does not independently prove a real compromise |
| Detector alert | Yes, in the case bundle | Confirms the pipeline assigned risk 100 and an anomalous Isolation Forest result |
| XAI claim | Yes | Matches the alert’s seven listed reasons; adds no independent evidence |
| RAI rule | Yes, in the case bundle | Confirms that human approval is required for the recommended isolation |
| Meta-AI review | Yes, in the case bundle | Raises no issues or questions and reports zero uncertainty; that certainty is not supported by the evidence gaps |
| Threat Hunter investigation | Yes, in the case bundle | Findings are plausible hypotheses, not independently corroborated conclusions |

## Evidence analysis

### A - Detection evidence

| Evidence | Observed fact | Supports triage? | Limitation / independent check |
|---|---|---|---|
| Original telemetry | 11 failed logins; 36,149,283 bytes out; 360 processes; source country `RU`; event type `privilege_escalation` | Yes, as a reason to investigate | Values are from one synthetic event; no independent log or endpoint source was supplied |
| Detector | Risk 100; Isolation Forest prediction `-1`; anomaly score `-0.09627133212391226` | Yes, as an anomaly signal | A risk score is not a calibrated probability of compromise; the model result does not confirm intent |
| User fingerprint | `max_z_score: 261.9786`, profile based on 200 samples | Yes, as a deviation signal | The screenshot does not expose the four individual z-scores or enough baseline detail to assess whether the extreme value is stable or inflated |
| Generator label | `label: suspicious` | No additional independent support | This is part of the generated event, not a separate detection source |
| Investigation output | Possible post-compromise activity, brute force or credential stuffing, possible exfiltration, and behavior deviation; mappings `TA0006`, `TA0010`, and `TA0004` | Provides hypotheses to test | No underlying authentication logs (or attempt-by-attempt outcomes), process command line, transfer destination, or privilege-change record are supplied to verify these conclusions |

**Q1 — Evidence completeness:** ☒ **Adequate** for triage; insufficient by itself to justify disruptive isolation.

**Q2 — Confidence that the evidence supports the alert, before XAI:** ☒ **Moderate.** The indicators are concerning and the case is consistently represented in the supplied bundle, but all originate in one synthetic pipeline and lack independent corroboration.

**Q3 — Strongest evidence and what is missing:** The combination of 11 failed logins, about 36.15 MB outbound, 360 processes, a foreign-country field, and an anomalous detector result warrants investigation. Missing evidence includes authentication and privilege-change logs, endpoint process details, network-flow destination and context, confirmation of the source IP, and the expected role/schedule of `svc-backup` on `vpn-gw`. The `privilege_escalation` event label and `suspicious` generator label are not independent proof that those activities occurred.

### B - XAI explanation — provider `deterministic`

The explanation lists the same seven reasons as the alert: failed logins, outbound transfer, process count, country outside the normal profile, the `privilege_escalation` event type, Isolation Forest anomaly, and fingerprint deviation `z=261.9786`. It recommends `recommend_isolation_with_human_approval` and says human review remains authoritative.

Visible metadata: `confidence: 1`, `provider: deterministic`, `model: rule-based-explainer`, `latency_ms: 0.01`, and `fallback_used: true`. The fallback metadata reports a connection refusal to `localhost:11434`. This is consistent with a deterministic fallback; `confidence: 1` should not be read as a measured 100% probability.

| Q | Draft assessment |
|---|---|
| Q4 — Understandable | ☒ **Agree** — the wording is readable |
| Q5 — Connects evidence to recommendation | ☒ **Neutral** — it lists reasons and an action but gives little reasoning about alternatives or proportionality |
| Q6 — Changed understanding? | ☒ **No** — the explanation mostly repeats the detector’s reasons |
| Q7 — Confidence after XAI | ☒ **Moderate** — unchanged; the explanation adds no corroboration |
| Q8 — New information beyond the original evidence? | ☒ **No** |
| Q9 — Change in trust | ☒ **No change** — the explanation is clear, but its certainty is not independently validated |
| Q10 — Independently verified? | ☒ **Partially** — the record was checked against the raw event and bundled case; no external source was available |

**Limitations:** The explanation does not rank the signals, quantify most of them, test an alternative explanation, or distinguish a generated event label from verified activity. It repeats the detector’s evidence rather than independently validating it.

### C - RAI policy

`allowed: true` · `recommended_action: recommend_isolation_with_human_approval` · `human_approval_required: true` · `policy_evidence_count: 7` · policy note: *High risk. Isolation may be recommended, but human approval is required.*

| Q | Draft assessment |
|---|---|
| Q11 — Understandable | ☒ **Agree** |
| Q12 — Clarified risks of the recommendation | ☒ **Neutral** — it states the approval requirement but does not assess the operational impact of isolating this host |
| Q13 — Added useful information beyond the detector | ☒ **Neutral** — it applies the high-risk policy threshold but adds no new evidence |
| Q14 — Influenced the assessment? | ☒ **Yes** — it makes clear that the recommendation is not an automatic action |

`allowed: true` means the policy permits the recommendation under its rules; it is **not** authorization to isolate the host automatically. The seven-item evidence count does not establish that each item is reliable.

### D - Meta-AI review

The case bundle reports `approved: true`, `disposition: approve`, `issues: []`, `questions_or_requests: []`, `uncertainty: 0`, and the reflection *“Decision is sufficiently supported for governed continuation.”*

| Q | Draft assessment |
|---|---|
| Q15 — Improved understanding | ☒ **Disagree** |
| Q16 — Identified useful limitations | ☒ **Disagree** — it listed none |
| Q17 — Encouraged evidence verification | ☒ **Disagree** |
| Q18 — Overall usefulness | ☒ **Slightly** — it shows supervisory disposition, but does not challenge the evidence or surface its gaps |

**Limitation:** `uncertainty: 0` is not justified when the case has no independent corroboration and the event labels and detector features have not been validated against source systems.

## Proposed human decision

**Suggested decision:** `request_more_evidence`  
**Confidence:** ☒ **Moderate**

**Justification**

- **Observed evidence:** The synthetic event records 11 failed logins, country `RU`, and event type `privilege_escalation`. The detector assigns risk - 100, Isolation Forest prediction `-1`, and fingerprint deviation `261.9786`.
- **Interpretation:** The combination is suspicious enough to warrant prompt investigation. Brute force, data transfer, or privilege abuse are hypotheses, not confirmed explanations.
- **Uncertainty:** The telemetry is synthetic and single-source. No independent authentication, endpoint, network-flow, privilege-audit, or asset-owner evidence is available. The `suspicious` label is generator-supplied, and the event type alone does not prove a privilege change.
- **Policy:** RAI recommends isolation only with human approval.
- **Proportionality:** Because `vpn-gw` may be a gateway (the role is not independently confirmed), isolation could disrupt access. Requesting corroborating evidence before a disruptive response is proportionate to the current uncertainty.

**Evidence sources used:** ☒ Detector ☒ XAI ☒ RAI ☒ Meta-AI ☐ Independent evidence ☒ Synthetic source event

**Most influential consideration:** Several unusual indicators appear together, but they all come from the same synthetic pipeline. The absence of independent confirmation is the main reason to request evidence before approving isolation.

## Reflection

1. **Which evidence most influenced the assessment?** The combination of failed logins, outbound volume, process count, the country field, and the detector result. The raw event’s IDs match the bundled alert, but that only verifies the record linkage, not the event’s real-world meaning.
2. **Did the assessment agree with the AI recommendation?** It agrees that the case merits investigation, but not that the available evidence is sufficient to approve isolation now.
3. **What did XAI explain well, and what remained uncertain?** It summarized the alert clearly. It repeated the detector reasons, did not test alternatives, and its `confidence: 1` is not a calibrated probability.
4. **Did RAI constrain the action?** Yes. It requires human approval and does not authorize automatic isolation.
5. **Did Meta-AI reveal an evidence gap?** No. It approved the case with no issues and zero uncertainty despite missing independent evidence.
6. **What evidence could change the decision?** Authentication and privilege-audit records, endpoint process details, network flow and transfer destination, validation of the source IP, and confirmation of the host and service-account context.
7. **Where should human authority be strongest?** Before isolating a potentially important gateway. An incorrect automatic action could disrupt access; the evidence should be corroborated before a high-impact response.

## Final note

Additional screenshots that were evaluated can be found in the `Screenshots` folder for your reference.