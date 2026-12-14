"""
test_pqc_vajra_contracts.py — Contract & Regression Tests for QCG <-> VAJRA & /hybrid/dispatch
"""

import hashlib
import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from pqc_client import ICRPQCClient
from vajra_client import VajraClient
from web_server import app


def test_build_vajra_provenance_request_preserves_signature_key_and_canonical_payload():
    payload = {"b": 2, "a": 1}
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()
    envelope = {
        "envelope_id": "ev-001",
        "schema_version": "2.1.0-pqc-adapter",
        "trace_id": "qsutra-test-001",
        "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
        "algorithm_id": "FIPS-204-ML-DSA-65",
        "profile_id": "PQC-ML-DSA-65",
        "profile_version": "1.0.0",
        "classification": "POST_QUANTUM",
        "public_key_id": "key-001",
        "public_key_b64": "BASE64_PUBKEY",
        "signature_type": "PQC_ML_DSA_65",
        "signature_b64": "BASE64_SIG",
        "signing_timestamp": "2026-12-14T00:00:00Z",
        "verification_outcome": "VERIFIED",
        "canonical_digest": digest,
        "payload": payload,
    }

    req = ICRPQCClient.build_vajra_provenance_request(envelope)
    assert req["actor_id"] == "QCG-GATEWAY-CORE"
    assert req["capability_id"] == "qcg.pqc.software_crypto"
    assert req["dataset_id"] == "q-sutra-pqc-evidence"
    meta = req["metadata"]
    assert meta["public_key_b64"] == "BASE64_PUBKEY"
    assert meta["signature_b64"] == "BASE64_SIG"
    assert meta["canonical_payload"] == '{"a":1,"b":2}'
    assert hashlib.sha256(meta["canonical_payload"].encode("utf-8")).hexdigest() == digest


def test_vajra_check_replay_equality_uses_get_query_param():
    client = VajraClient(base_url="https://vajra.example.test", tantra_secret="sec-123")
    with patch.object(client, "_request", return_value=(200, {"success": True, "result": {"equal": True}}, 5.0, None)) as m:
        status, body, err = client.check_replay_equality("trace-abc-123")
    assert status == 200
    assert body["success"] is True
    assert err is None
    m.assert_called_once_with(
        "GET",
        "/api/replay/equality?trace_id=trace-abc-123",
        headers={"Authorization": "Bearer sec-123"},
    )


def test_hybrid_dispatch_returns_503_on_blocked_workload():
    client = TestClient(app)
    resp = client.post(
        "/hybrid/dispatch",
        json={
            "service_id": "test-svc",
            "operation": "hybrid_submit",
            "payload": {
                "workload_id": "dispatch-blocked-64q",
                "workload_type": "QUANTUM",
                "problem_size": 64,
                "classical_fallback_acceptable": False,
            },
        },
    )
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "FAILED"
    assert body["response"]["execution_path"] == "BLOCKED"
