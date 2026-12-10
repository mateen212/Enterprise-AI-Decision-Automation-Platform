# ADR-005: Deterministic policy owns purchase authorization

- Status: Accepted
- Date: 2026-12-10
- Context: ML and LLM can be uncertain and should not be sole business authority.
- Options: AI-generated final action; deterministic policy with AI evidence; human-only processing.
- Decision: Module 8 evaluates tenant policy and treats ML/LLM evidence as advisory; required human approvals remain distinct records.
- Consequences: Decisions are reproducible and reviewable but require policy ownership and maintenance. Policy thresholds and automatic-approval eligibility are business governance choices.
