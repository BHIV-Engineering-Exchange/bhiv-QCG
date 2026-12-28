"""Tests for ENG-013 Workstream B: PQC-signed quantum execution evidence & sidecar certificates."""

from fastapi.testclient import TestClient

import config
import web_server


def test_hybrid_submit_signs_actual_execution_evidence_and_attaches_to_certificate(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EVIDENCE_LEDGER_PATH", str(tmp_path / "evidence_ledger.json"))
    monkeypatch.setattr(config, "ICR_PQC_SIGNING_KEY_ID", "pk-6b10d37d3f809c45")
    monkeypatch.setattr(config, "PQC_EVIDENCE_POLICY", "on_request")

    captured = {}

    class FakePQCClient:
        def evidence_envelope(self, **kwargs):
            captured["kwargs"] = kwargs
            return {
                "envelope_id": "ev-quantum-001",
                "algorithm_id": "ML-DSA-65",
                "profile_id": "PQC-ML-DSA-65",
                "public_key_id": kwargs["key_id"],
                "canonical_digest": "d" * 64,
                "signature_b64": "c2lnbmF0dXJl",
                "public_key_b64": "cHVibGlj",
                "chain_hash": "c" * 64,
                "merkle_root": "m" * 64,
            }

    monkeypatch.setattr(web_server, "_get_pqc_client", lambda: FakePQCClient())
    client = TestClient(web_server.app)

    qasm = 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[2];\ncreg c[2];\nh q[0];\ncx q[0],q[1];\nmeasure q -> c;\n'
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 2,
            "shots": 128,
            "target_backend": "aer_simulator",
            "execution_options": {"pqc_sign": True},
            "workload": {"workload_id": "eng013-bell-pqc", "qasm_payload": qasm},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    ev = body["evidence"]
    assert ev["pqc_status"] == "SIGNED"
    assert ev["pqc_envelope_id"] == "ev-quantum-001"
    assert ev["pqc_key_id"] == "pk-6b10d37d3f809c45"
    bound = captured["kwargs"]["payload"]
    assert bound["trace_id"] == ev["trace_id"]
    assert bound["merkle_root"] == ev["merkle_root"]
    assert set(bound["counts"].keys()).issubset({"00", "11"})

    cert_resp = client.get(f"/evidence/certificate/{ev['trace_id']}")
    assert cert_resp.status_code == 200
    cert = cert_resp.json()
    assert cert["cryptography"]["algorithm"] == "ECDSA"
    assert cert["pqc_cryptography"]["status"] == "SIGNED"
    assert cert["pqc_cryptography"]["envelope_id"] == "ev-quantum-001"
    assert cert["pqc_cryptography"]["public_key_id"] == "pk-6b10d37d3f809c45"


def test_hybrid_submit_optional_pqc_preserves_quantum_result_when_icr_down(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EVIDENCE_LEDGER_PATH", str(tmp_path / "evidence_ledger.json"))
    monkeypatch.setattr(config, "PQC_EVIDENCE_POLICY", "optional")

    class FailingPQCClient:
        def evidence_envelope(self, **kwargs):
            raise RuntimeError("ICR unreachable")

    monkeypatch.setattr(web_server, "_get_pqc_client", lambda: FailingPQCClient())
    client = TestClient(web_server.app)

    qasm = 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[1];\ncreg c[1];\nx q[0];\nmeasure q -> c;\n'
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 1,
            "shots": 64,
            "target_backend": "aer_simulator",
            "workload": {"workload_id": "eng013-x-fallback", "qasm_payload": qasm},
        },
    )
    assert resp.status_code == 200
    ev = resp.json()["evidence"]
    assert ev["pqc_status"] == "UNAVAILABLE"


def test_hybrid_submit_required_pqc_fails_closed_503_when_icr_down(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "EVIDENCE_LEDGER_PATH", str(tmp_path / "evidence_ledger.json"))
    monkeypatch.setattr(config, "PQC_EVIDENCE_POLICY", "required")

    class FailingPQCClient:
        def evidence_envelope(self, **kwargs):
            raise RuntimeError("ICR unreachable")

    monkeypatch.setattr(web_server, "_get_pqc_client", lambda: FailingPQCClient())
    client = TestClient(web_server.app)

    qasm = 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[1];\ncreg c[1];\nx q[0];\nmeasure q -> c;\n'
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 1,
            "shots": 64,
            "target_backend": "aer_simulator",
            "workload": {"workload_id": "eng014-required-fail-closed", "qasm_payload": qasm},
        },
    )
    assert resp.status_code == 503
