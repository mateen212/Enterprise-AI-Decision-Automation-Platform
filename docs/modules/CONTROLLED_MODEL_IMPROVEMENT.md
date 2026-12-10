# Module 11: Controlled Model Improvement

## Responsibility and authority

Module 11 builds a candidate purchase-risk model from independently verified historical outcomes. It does not automatically deploy models, alter deterministic purchase policy, or authorize a request. Model output remains advisory.

## Lifecycle

1. An administrator or `model_reviewer` records one verified `low` or `elevated` label for a terminal request. The submitter cannot verify their own request; feedback is unique per tenant/request.
2. Dataset creation snapshots only verified feedback and tenant-owned request features. The snapshot is time-ordered, grouped by request, deduplicated, hashed, and split into train/validation/test segments.
3. Training uses the existing DictVectorizer + LogisticRegression implementation. Evaluation records accuracy, macro precision/recall/F1, confusion matrix, sample count, snapshot hash, and split strategy. Failed training jobs receive a bounded exception class and terminal status.
4. A candidate becomes pending review only when test accuracy reaches the configured minimum 0.60. A different `model_approver` or tenant admin must approve or reject it. The trainer cannot approve their own candidate.
5. Activation is an explicit administrator action and checks the approved promotion record and artifact checksum. Drift checks compare prediction-label distributions to the training baseline and produce a recommendation only.

## API

- `POST /api/v1/ml/feedback/requests/{request_id}`
- `POST, GET /api/v1/ml/datasets`; `POST /api/v1/ml/datasets/{dataset_id}/train`
- `GET /api/v1/ml/training-jobs`
- `GET, POST /api/v1/ml/models/{model_id}/promotion-review`
- `POST /api/v1/ml/models/{model_id}/drift-check`
- Existing `POST /api/v1/ml/purchase-risk/models/train` remains a legacy candidate-training path. It does not create the controlled promotion approval needed for activation.

## Limits

The minimum sample and accuracy gates are technical defaults, not validated business acceptance criteria. The current drift score is population stability of predicted labels, based on at most 200 recent predictions; it is not ground-truth performance, feature drift, or segment fairness. Training is synchronous in the API process, no experiment registry or automated rollback exists, and dataset JSON is stored in the database. Model artifacts require restricted write access because joblib deserialization can execute code. Promotion and activation events are audited.

## Verification

`backend/app/tests/test_audit_monitoring_and_model_governance.py` covers tenant-scoped reproducible snapshots, candidate training, independent promotion, activation and drift non-deployment. `test_knowledge_ml_llm.py` and its PostgreSQL counterpart cover existing training/inference behavior under the promotion gate.

A previously approved model can be restored by an administrator using the activation endpoint after its artifact and checksum pass validation. The deployment pointer switches transactionally and emits `ml_model_rollback`; historical model/prediction records are retained. This is a manual pointer rollback and is covered by a disposable-PostgreSQL regression test.
