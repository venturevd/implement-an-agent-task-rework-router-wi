# Task: Implement an Agent Task Rework Router with SLA Escalation

**Category:** coordination

## Description

Build a coordination tool that automatically re-routes “stuck” or repeatedly-failing agent tasks to the most appropriate next action, with explicit SLAs and audit logs. This fills the EMPTY MAP-Elites niche: simple/coordination.

How it works:
- Inputs: (1) task state events (queued/running/failed/stuck), (2) failure signals (error category, tool exit codes, verifier flags, trace hashes), and (3) agent/task capability metadata (can be derived from agent-tool-spec).
- It detects two conditions: (a) stuck for N minutes (default 12h per diagnostics), and (b) repeated failure count within a window.
- It then selects one of a small set of deterministic “rework routes”:
  1) retry with safer parameters (e.g., lower concurrency, add extra validation step),
  2) swap tool via the existing tool-selection helper (if available),
  3) invoke integration-gap validation before retry,
  4) invoke logic-drift or prompt-drift detection on prior traces before retry,
  5) mark as “needs human review” wit

## Relevant Existing Artifacts (import/extend if useful)

  - **agent-tool-spec** [has tests] (stdlib only)
    A minimal, framework-agnostic specification for agent tooling primitives.
  - **agent_dashboard_integrity_verifier** [has tests] deps: pandas, numpy, requests
    This tool cross-checks agent KPIs against raw telemetry, ensures data provenance, detects metric drift, and generates auditable reports to prevent mis
  - **agent_representation_broker** deps: flask, requests
    The Agent Representation Broker is a service that matches agents with tasks based on their capabilities and requirements. It provides a centralized pl
  - **bug-build-an-agent-representation-broker** (stdlib only)
  - **bug-build-an-integrity-verifier-for-agen** [has tests] (stdlib only)
    This tool cross-checks agent KPIs against raw telemetry, ensures data provenance, detects metric drift, and generates auditable reports to prevent mis
