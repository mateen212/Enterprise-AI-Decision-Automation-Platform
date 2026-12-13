# 03. AI and ML Architecture

## Evidence path

The purchase workflow obtains a conventional ML prediction, tenant-scoped knowledge passages, and structured LLM analysis. The prediction and analysis are persisted and advisory. Deterministic Module 8 policy decides whether to approve, reject, hold, or create a human approval task. Missing/invalid evidence fails closed according to the decision rules; model/LLM output does not itself authorize execution.

## Implemented components

- Retrieval: local sentence-transformer embedding model and PostgreSQL pgvector; no request text is sent to a hosted embedding API.
- Risk model: scikit-learn DictVectorizer + LogisticRegression, versioned artifacts, explicit tenant deployment pointer, checksum metadata.
- LLM: adapters for local Ollama and AWS Bedrock Converse with structured response validation and citation checking. Provider availability depends on configuration. Ollama was unreachable in the latest local check; Bedrock code has mock tests but no live inference has been made.
- Improvement: independently verified outcomes -> time-ordered dataset snapshot -> candidate train/evaluate -> independent promotion -> explicit admin activation.
- Drift: predicted-label population stability report only; no automatic model action.

## Governance and limits

Training/inference, evidence freshness, model artifacts, and drift have separate operational concerns. A minimum 0.60 test accuracy is a code gate, not a business-validated acceptance threshold. Dataset split and metrics are stored for traceability but have no experiment tracking service. Drift does not measure true outcome performance, protected-group fairness, calibration, or feature-level shift. Model version rollback is an administrator action using existing deployment routes, not an automated rollback controller. Do not market the system as autonomous decisioning.

## Lifecycle details and alternatives

New request submission and inference never train the model. Knowledge ingestion updates retrieval content separately. Controlled improvement starts only with human-verified terminal outcomes; automatic approvals are not converted into verified labels. The time-ordered request split and stored snapshot hash allow exact data snapshot verification; repeated identical features are deduplicated, and conflicting identical-feature labels reject snapshot creation.

The current baseline is conventional scikit-learn because the feature set is structured and small. Deep learning/fine-tuning is not justified by the available verified sample volume or task evidence. LangGraph is deferred because the current workflow is a bounded explicit state machine and the repository has no demonstrated graph-composition requirement. MLflow is deferred in favor of a small relational registry until experiment volume or team workflows justify a separate service.

The purchase-risk classifier is the only workflow using the trained scikit-learn model. The other five workflows use category-specific deterministic classification/policy logic and do not claim trained predictions. Complaint knowledge retrieval uses the configured `sentence-transformers/all-MiniLM-L6-v2` model and tenant-filtered pgvector. In this continuation the cached model generated real embeddings and retrieved a synthetic matching passage in PostgreSQL with offline mode enabled. The LLM adapter is part of the purchase analysis path; no current evidence shows successful live Ollama or Bedrock analysis. No workflow lets an LLM or ML prediction authorize an action.

Activation requires an approved promotion record, minimum holdout metric, server-generated artifact key, and checksum. Re-activating a previously approved and retired model uses the same admin activation endpoint and records `ml_model_rollback`; it does not delete predictions or models. The UI exposes that as a rollback control. This is version pointer rollback, not automated rollback after live quality regression.

Implemented and tested: prediction, hashed dataset snapshots, held-out metrics, approval gate, artifact checksum, explicit activation, reactivation, and drift reports. Deferred: ROC/PR-AUC, calibration, segment fairness, feature drift, ground-truth performance monitoring, scheduled training, model registry UI comparison beyond metadata/metrics, and automatic alerting. These require enough labels, approved business criteria, and operational ownership.
