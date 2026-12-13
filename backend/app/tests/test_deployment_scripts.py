from backend.app.scripts.migrate_and_provision_runtime_role import _scram_verifier


def test_scram_verifier_is_salted_and_does_not_contain_plaintext_password():
    password = "synthetic-runtime-password-for-unit-test"
    verifier = _scram_verifier(password, salt=bytes(range(16)))
    assert verifier.startswith("SCRAM-SHA-256$4096:")
    assert password not in verifier
    assert len(verifier.rsplit("$", 1)[1].split(":", 1)) == 2
