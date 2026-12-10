# ADR-006: Controlled candidate training and promotion

- Status: Accepted
- Date: 2026-12-10
- Context: Training on unverified or tenant-mixed examples and direct deployment creates governance risk.
- Options: Automatic retraining/deployment; admin-supplied examples; verified labels, immutable dataset, independent review, explicit activation.
- Decision: Use verified tenant feedback, hashed time-ordered snapshots, held-out evaluation, independent promotion, and explicit activation with artifact checksum verification.
- Consequences: Adds review steps and minimum data requirements; current accuracy threshold and drift signal require validation and are not production-quality model governance alone.
