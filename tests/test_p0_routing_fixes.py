"""
test_p0_routing_fixes.py — Regression Tests for QCG P0 Routing & Blocking Fixes

Verifies:
  1. Blocked execution with classical_fallback_acceptable=False returns HTTP 503 and status='FAILED' (never 200 SUCCESS).
  2. Explicit unknown target_backend never falls through to qiskit-aer-local.
  3. Hardware-only request (requires_live_hardware=True) never routes to local Aer simulator.
  4. Permitted classical fallback (64-qubit workload) returns 200 SUCCESS with execution_path='FALLBACK'.
  5. Valid OpenQASM Bell circuit on local simulator returns 200 SUCCESS with counts.
"""

from fastapi.testclient import TestClient

from web_server import app


client = TestClient(app)


def test_qcg_64q_no_provider_fallback_forbidden_returns_503_failed():
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 64,
            "classical_fallback_acceptable": False,
            "workload": {"workload_id": "p0-64q-blocked"},
        },
    )
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "FAILED"
    assert body["response"]["execution_path"] == "BLOCKED"
    assert isinstance(body["error"], str) and len(body["error"]) > 0


def test_qcg_64q_no_provider_fallback_allowed_returns_200_fallback():
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 64,
            "classical_fallback_acceptable": True,
            "workload": {"workload_id": "p0-64q-fallback"},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["response"]["execution_path"] == "FALLBACK"
    assert body["response"]["classification"] == "CLASSICAL"


def test_qcg_explicit_unknown_backend_never_uses_aer():
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 2,
            "requires_live_hardware": True,
            "classical_fallback_acceptable": False,
            "target_backend": "unconfigured-assurance-backend",
            "workload": {"workload_id": "p0-unknown-backend"},
        },
    )
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "FAILED"
    assert body["response"]["execution_path"] == "BLOCKED"
    assert isinstance(body["error"], str) and len(body["error"]) > 0
    assert body["response"]["provider_id"] != "qiskit-aer-local"


def test_qcg_hardware_only_without_target_never_uses_aer():
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 2,
            "requires_live_hardware": True,
            "classical_fallback_acceptable": False,
            "workload": {"workload_id": "p0-hw-only"},
        },
    )
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "FAILED"
    assert body["response"]["execution_path"] == "BLOCKED"
    assert isinstance(body["error"], str) and len(body["error"]) > 0


def test_qcg_valid_openqasm_local_simulator_succeeds():
    qasm = 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[2];\ncreg c[2];\nh q[0];\ncx q[0],q[1];\nmeasure q -> c;\n'
    resp = client.post(
        "/hybrid/submit",
        json={
            "workload_type": "QUANTUM",
            "problem_size": 2,
            "shots": 64,
            "classical_fallback_acceptable": False,
            "workload": {"workload_id": "p0-valid-bell", "qasm_payload": qasm},
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["response"]["classification"] == "QUANTUM_LOCAL"
    payload = body["response"]["orchestrator_result"]["classified_result"]["result_payload"]
    assert sum(payload["counts"].values()) == 64
