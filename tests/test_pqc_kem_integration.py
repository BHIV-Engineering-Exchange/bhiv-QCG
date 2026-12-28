"""Tests for ENG-011 Phase 2 & 4: QCG persistent ML-KEM-768 key reuse & honest PARTIAL status."""

import pytest

import config
from pqc_client import ICRPQCClient, ICRPQCError


def test_run_vertical_slice_uses_configured_kem_key_without_keygen(monkeypatch):
    client = ICRPQCClient(base_url="http://127.0.0.1:9999", execution_token="tok")
    monkeypatch.setattr(config, "ICR_PQC_SIGNING_KEY_ID", "pk-dsa-test")
    monkeypatch.setattr(config, "ICR_PQC_KEM_KEY_ID", "pk-kem-test")

    calls = []

    def fake_request(method, endpoint, body=None, authenticated=True):
        calls.append((method, endpoint, body))
        if endpoint == "/api/v1/pqc/keys/generate":
            raise AssertionError("generate_key must NOT be called when keys are configured")
        if endpoint == "/api/v1/pqc/kem/encapsulate":
            assert body["recipient_key_id"] == "pk-kem-test"
            return {"session_id": "kem-1", "ciphertext_b64": "AAAA"}
        if endpoint == "/api/v1/pqc/kem/decapsulate":
            assert body["key_id"] == "pk-kem-test"
            return {"session_id": "kem-decap-1", "decapsulated": True}
        if endpoint == "/api/v1/pqc/kem/confirm":
            if not body.get("expected_mac_hex"):
                return {"confirmed": True, "confirmation_mac_hex": "deadbeef"}
            assert body["expected_mac_hex"] == "deadbeef"
            return {"confirmed": True, "confirmation_mac_hex": "deadbeef"}
        if endpoint == "/api/v1/pqc/sign":
            return {
                "algorithm_id": "ML-DSA-65",
                "classification": "POST_QUANTUM",
                "payload_sha256": "abc",
                "signature_b64": "sig",
                "public_key_b64": "pub",
            }
        if endpoint == "/api/v1/pqc/verify":
            return {"verified": True, "reason": "OK"}
        if endpoint == "/api/v1/pqc/evidence/envelope":
            return {"envelope_id": "ev-1", "payload": body["payload"]}
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    monkeypatch.setattr(client, "_request", fake_request)
    res = client.run_vertical_slice({"op": "test"})
    assert res["status"] == "COMPLETED"
    assert res["kem"]["status"] == "CONFIRMED"
    assert res["kem"]["key_confirmed"] is True
    assert res["kem"]["key_source"] == "CONFIGURED_PERSISTENT_KEY"
    assert res["kem"]["key_id"] == "pk-kem-test"


def test_run_vertical_slice_reports_partial_when_kem_skipped_read_only(monkeypatch):
    client = ICRPQCClient(base_url="http://127.0.0.1:9999", execution_token="tok")
    monkeypatch.setattr(config, "ICR_PQC_SIGNING_KEY_ID", "pk-dsa-test")
    monkeypatch.setattr(config, "ICR_PQC_KEM_KEY_ID", "")

    def fake_request(method, endpoint, body=None, authenticated=True):
        if endpoint == "/api/v1/pqc/keys/generate":
            raise ICRPQCError(403, {"error_code": "KEYSTORE_READ_ONLY", "message": "read-only"})
        if endpoint == "/api/v1/pqc/sign":
            return {
                "algorithm_id": "ML-DSA-65",
                "classification": "POST_QUANTUM",
                "payload_sha256": "abc",
                "signature_b64": "sig",
                "public_key_b64": "pub",
            }
        if endpoint == "/api/v1/pqc/verify":
            return {"verified": True, "reason": "OK"}
        if endpoint == "/api/v1/pqc/evidence/envelope":
            return {"envelope_id": "ev-2", "payload": body["payload"]}
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    monkeypatch.setattr(client, "_request", fake_request)
    res = client.run_vertical_slice({"op": "test"})
    assert res["status"] == "PARTIAL"
    assert res["kem"]["status"] == "SKIPPED_KEYSTORE_READ_ONLY"
    assert res["kem"]["key_confirmed"] is False


def test_run_vertical_slice_does_not_swallow_unauthorized_or_wrong_profile(monkeypatch):
    client = ICRPQCClient(base_url="http://127.0.0.1:9999", execution_token="tok")
    monkeypatch.setattr(config, "ICR_PQC_KEM_KEY_ID", "pk-wrong-key")

    def fake_request(method, endpoint, body=None, authenticated=True):
        raise ICRPQCError(400, {"error_code": "KEY_PROFILE_MISMATCH", "message": "wrong profile"})

    monkeypatch.setattr(client, "_request", fake_request)
    with pytest.raises(ICRPQCError) as exc:
        client.run_vertical_slice({"op": "test"})
    assert exc.value.status_code == 400
