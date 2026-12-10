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

## Safety and limitations

Supported task is `purchase_risk`; labels are `low` and `elevated`; feature names are
`amount`, `budget_remaining`, `category`, `currency`, `department`, and `vendor`. The model is a
small demonstration baseline, not a validated production risk model. Accuracy on a small
caller-supplied holdout is not evidence of fairness or generalization. Predictions are advisory;
they do not authorize actions. Training is explicit and never happens during request inference.

Artifacts are created internally and stored under tenant/model UUID paths. Joblib is a pickle
format; do not allow untrusted writes to the artifact mount. Migration `8b7e3d1f6c42` adds
evaluation/artifact metadata and the deployment pointer.
