# Module 5: conventional ML engine

## Implemented

- Tenant-admin training from 8-10,000 labeled purchase examples using
  `DictVectorizer` + `LogisticRegression`.
- Deterministic stratified 25% holdout evaluation, training-data hash, metrics, generated version,
  and server-owned joblib artifact.
- Stratification and `class_weight="balanced"` mitigate class imbalance; the observed label
  distribution is stored with model metadata. These measures do not guarantee representative
  evaluation or fairness.
- Candidate models require explicit activation and at least 0.60 holdout accuracy.
- A tenant/task deployment pointer is updated while holding a lock on the tenant row; its
  `(tenant_id, task_type)` primary key ensures one deployment per task.
- Stored prediction records include tenant/request/model IDs, version in the response, confidence,
  supported feature summary, and timestamp.
- A local-development-only initial-model bootstrap accepts a curated synthetic JSON dataset through
  the tenant UI, verifies the supported feature schema and class counts, hashes and persists the
  deterministic split, and creates a normal candidate plus independent promotion review. It is
  denied outside `ENVIRONMENT=development`, refuses when a model is active, and never activates a
  candidate.

## Safety and limitations

Supported task is `purchase_risk`; labels are `low` and `elevated`; feature names are
`amount`, `budget_remaining`, `category`, `currency`, `department`, and `vendor`. The model is a
small demonstration baseline, not a validated production risk model. Accuracy on a small
caller-supplied holdout is not evidence of fairness or generalization. Predictions are advisory;
they do not authorize actions. Training is explicit and never happens during request inference.
Synthetic bootstrap metrics describe only synthetic data and must not be presented as business
performance. A separate reviewer must approve a candidate, and an administrator must activate it.

Artifacts are created internally and stored under tenant/model UUID paths. Joblib is a pickle
format; do not allow untrusted writes to the artifact mount. Migration `8b7e3d1f6c42` adds
evaluation/artifact metadata and the deployment pointer.
