from backend.app.db.base import Base
import backend.app.models  # noqa: F401


def test_all_blueprint_entities_are_registered():
    expected = {
        "tenants",
        "users",
        "roles",
        "user_roles",
        "business_requests",
        "request_events",
        "request_attachments",
        "policies",
        "knowledge_documents",
        "knowledge_chunks",
        "ml_models",
        "ml_predictions",
        "workflow_runs",
        "agent_tasks",
        "decisions",
        "approval_tasks",
        "integrations",
        "automation_actions",
        "audit_logs",
        "verified_feedback",
        "model_datasets",
        "model_promotion_approvals",
        "model_training_jobs",
        "model_drift_reports",
    }

    assert expected.issubset(set(Base.metadata.tables))
