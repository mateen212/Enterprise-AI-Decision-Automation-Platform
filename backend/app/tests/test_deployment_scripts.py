import json
from pathlib import Path

from backend.app.scripts.migrate_and_provision_runtime_role import _scram_verifier


def test_scram_verifier_is_salted_and_does_not_contain_plaintext_password():
    password = "synthetic-runtime-password-for-unit-test"
    verifier = _scram_verifier(password, salt=bytes(range(16)))
    assert verifier.startswith("SCRAM-SHA-256$4096:")
    assert password not in verifier
    assert len(verifier.rsplit("$", 1)[1].split(":", 1)) == 2


def test_bedrock_task_policy_scopes_inference_and_status_to_configured_arns():
    repository_root = Path(__file__).resolve().parents[3]
    template_path = repository_root / "infra/terraform/policies/bedrock-invoke.json.tftpl"
    model_arns = [
        "arn:aws:bedrock:us-east-1::foundation-model/example-model",
        "arn:aws:bedrock:us-east-1:123456789012:inference-profile/example-profile",
    ]
    template = template_path.read_text(encoding="utf-8")
    rendered = template.replace("${jsonencode(model_arns)}", json.dumps(model_arns))
    policy = json.loads(rendered)

    statement = policy["Statement"][0]
    assert set(statement["Action"]) == {
        "bedrock:InvokeModel",
        "bedrock:GetFoundationModel",
        "bedrock:GetInferenceProfile",
    }
    assert statement["Resource"] == model_arns
    assert "*" not in statement["Resource"]
