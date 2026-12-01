"""
tests/test_icr_integration_alignment.py — Verification Suite for EXT-QCG-01

Validates all three cross-repository alignment fixes requested by ICR:
1. SDK-to-ICR authentication contract (Option A: Authorization: Bearer <token>
   via constructor parameter or INSIGHT_EXECUTION_TOKEN, alongside X-Service-* headers)
2. Canonical QCG telemetry and verification endpoints (/qcg/verify,
   /qcg/telemetry/execution, /qcg/telemetry/contract_lineage,
   /qcg/telemetry/adapter_trace and their unprefixed /telemetry/* equivalents)
3. Truthful hardware metadata in IBMQMockHardwareAdapter and HardwareAdapter
   (LOCAL_SIMULATOR, hardware_access=False, simulated=True, QUANTUM_LOCAL)
"""

import asyncio
import json
import os
import sys
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from qiskit import QuantumCircuit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from adapters import HardwareAdapter
from execution_classification import ExecutionClassification
from execution_contract import ComputationExecutionContract
from ibmq_hardware_adapter import IBMQMockHardwareAdapter
from node_identity import NodeSigner
from platform_capability_sdk import PlatformCapabilitySDK
from provenance import sign_contract
from quantum_trust_provider import ClassicalTrustProvider
from sdk_auth import SDKAuthenticator
import web_server
import render_app


def _run_async(coro):
    """Execute an async route handler cleanly without socketpair side effects."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------------------
# 1. SDK-to-ICR Authentication Alignment (Option A)
# ---------------------------------------------------------------------------

class TestSDKBearerAuthentication:

    def test_authenticator_constructor_token_adds_bearer_header(self):
        auth = SDKAuthenticator(
            service_id="ICR-SDK-CLIENT",
            trust_provider=ClassicalTrustProvider(),
            execution_token="icr-secret-token-123",
        )
        headers = auth.build_auth_headers({"operation": "verify"})
        assert headers["Authorization"] == "Bearer icr-secret-token-123"
        assert headers["X-Service-ID"] == "ICR-SDK-CLIENT"
        assert "X-Service-Signature" in headers
        assert "X-Service-PublicKey" in headers
        assert "X-Trust-Level" in headers

    def test_authenticator_strips_duplicate_bearer_prefix(self):
        auth = SDKAuthenticator(
            service_id="ICR-SDK-CLIENT",
            execution_token="Bearer already-prefixed-token",
        )
        headers = auth.build_auth_headers({"test": 1})
        assert headers["Authorization"] == "Bearer already-prefixed-token"

    def test_authenticator_reads_insight_execution_token_env(self, monkeypatch):
        monkeypatch.setenv("INSIGHT_EXECUTION_TOKEN", "env-icr-token-456")
        auth = SDKAuthenticator(service_id="ICR-ENV-CLIENT")
        headers = auth.build_auth_headers({"hello": "world"})
        assert headers["Authorization"] == "Bearer env-icr-token-456"

    def test_authenticator_without_token_omits_authorization_header(self, monkeypatch):
        monkeypatch.delenv("INSIGHT_EXECUTION_TOKEN", raising=False)
        monkeypatch.setattr(config, "INSIGHT_EXECUTION_TOKEN", "")
        auth = SDKAuthenticator(service_id="NO-TOKEN-CLIENT")
        headers = auth.build_auth_headers({"hello": "world"})
        assert "Authorization" not in headers
        assert headers["X-Service-ID"] == "NO-TOKEN-CLIENT"

    def test_sdk_invoke_capability_sends_bearer_token_to_execution_endpoint(self, monkeypatch):
        captured_headers = {}

        def fake_urlopen(req, timeout=10):
            # Capture all headers on the outgoing urllib Request
            for k, v in req.header_items():
                captured_headers[k.lower()] = v

            url = req.full_url
            mock_resp = MagicMock()
            if url.endswith("/negotiate"):
                body = {"status": "NEGOTIATED", "negotiated_version": "1.0.0", "message": "ok"}
            elif url.endswith("/validate"):
                body = {"valid": True, "errors": [], "warnings": []}
            elif url.endswith("/platform/v1/services/ICR-EXEC-SVC"):
                body = {
                    "platform_service_id": "ICR-EXEC-SVC",
                    "endpoints": {"execution": "http://icr.local:9999/execute"},
                }
            elif url == "http://icr.local:9999/execute":
                body = {"status": "EXECUTED", "verdict": "APPROVED"}
            else:
                body = {}
            mock_resp.read.return_value = json.dumps(body).encode("utf-8")
            mock_resp.__enter__ = lambda s: s
            mock_resp.__exit__ = lambda s, *args: None
            return mock_resp

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

        sdk = PlatformCapabilitySDK(
            discovery_urls=["http://discovery.local:9010"],
            service_id="QCG-TEST-SDK",
            execution_token="live-icr-token-789",
        )
        result = sdk.invoke_capability(
            service_id="ICR-EXEC-SVC",
            operation="verify_and_replay",
            payload={"trace_id": "trace-icr-001"},
        )

        assert result.status == "SUCCESS"
        assert result.response == {"status": "EXECUTED", "verdict": "APPROVED"}
        assert captured_headers.get("authorization") == "Bearer live-icr-token-789"
        assert captured_headers.get("x-service-id") == "QCG-TEST-SDK"
        assert "x-service-signature" in captured_headers
        assert "x-service-publickey" in captured_headers
        assert "x-trust-level" in captured_headers


# ---------------------------------------------------------------------------
# 2. Telemetry & Verification Endpoint Alignment
# ---------------------------------------------------------------------------

class TestQCGTelemetryAndVerifyEndpoints:

    def test_expected_routes_registered_on_web_server_and_render_app(self):
        web_paths = {getattr(r, "path", "") for r in web_server.app.routes}
        expected_paths = {
            "/verify",
            "/qcg/verify",
            "/telemetry/execution",
            "/qcg/telemetry/execution",
            "/telemetry/contract_lineage",
            "/qcg/telemetry/contract_lineage",
            "/telemetry/adapter_trace",
            "/qcg/telemetry/adapter_trace",
        }
        assert expected_paths.issubset(web_paths)

        # Render monolith mounts web_server.app under /qcg
        mount_paths = {getattr(r, "path", "") for r in render_app.app.routes}
        assert "/qcg" in mount_paths

    def test_execution_contract_lineage_and_adapter_trace_roundtrip(self, monkeypatch):
        monkeypatch.setattr(config, "TELEMETRY_AUTH_REQUIRED", False)
        trace_id = f"trace-icr-{uuid.uuid4().hex[:8]}"

        # 1. Execution telemetry POST + GET
        exec_res = _run_async(
            web_server.record_execution_telemetry(
                web_server.ExecutionTelemetryPayload(
                    trace_id=trace_id,
                    contract_hash="chash-001",
                    ack="ACK:OK",
                    runtime_hash="rhash-001",
                    confidence=0.98,
                ),
                authorization=None,
            )
        )
        assert exec_res["status"] == "RECORDED"
        assert exec_res["trace_id"] == trace_id
        assert exec_res["trace_type"] == "execution"

        exec_query = _run_async(
            web_server.query_execution_telemetry(trace_id=trace_id, authorization=None)
        )
        assert exec_query["count"] >= 1
        assert exec_query["entries"][-1]["data"]["runtime_hash"] == "rhash-001"

        # 2. Contract lineage telemetry POST + GET
        lin_res = _run_async(
            web_server.record_contract_lineage_telemetry(
                web_server.ContractLineageTelemetryPayload(
                    trace_id=trace_id,
                    contract_version="2.0.0",
                    producer_type="QUANTUM",
                    governance_decisions=["TOKEN_VERIFIED", "GC_APPROVED"],
                    final_ack="COMPLETED",
                ),
                authorization=None,
            )
        )
        assert lin_res["status"] == "RECORDED"
        assert lin_res["trace_type"] == "contract_lineage"

        lin_query = _run_async(
            web_server.get_contract_lineage_telemetry_by_trace(trace_id=trace_id, authorization=None)
        )
        assert lin_query["count"] >= 1
        assert lin_query["entries"][-1]["data"]["governance_decisions"] == ["TOKEN_VERIFIED", "GC_APPROVED"]

        # 3. Adapter trace telemetry POST + GET
        adp_res = _run_async(
            web_server.record_adapter_trace_telemetry(
                web_server.AdapterTraceTelemetryPayload(
                    trace_id=trace_id,
                    adapter_type="HardwareAdapter",
                    producer_type="QUANTUM",
                    input_hash="in-001",
                    output_hash="out-001",
                ),
                authorization=None,
            )
        )
        assert adp_res["status"] == "RECORDED"
        assert adp_res["trace_type"] == "adapter"

        adp_query = _run_async(
            web_server.get_adapter_trace_telemetry_by_trace(trace_id=trace_id, authorization=None)
        )
        assert adp_query["count"] >= 1
        assert adp_query["entries"][-1]["data"]["adapter_type"] == "HardwareAdapter"

    def test_verify_records_execution_and_contract_lineage_telemetry(self, monkeypatch):
        monkeypatch.setattr(config, "TELEMETRY_AUTH_REQUIRED", False)
        trace_id = f"verify-trace-{uuid.uuid4().hex[:8]}"
        producer_id = f"ICR_PROD_{uuid.uuid4().hex[:6]}"
        signer = NodeSigner(node_id=producer_id, node_role="QUANTUM")

        contract = ComputationExecutionContract(
            producer_type="QUANTUM",
            producer_id=producer_id,
            payload={"operation": "bell_verify", "shots": 128},
            confidence=0.99,
            trace_id=trace_id,
            contract_version="2.0.0",
        )
        signed = sign_contract(contract, signer)

        req = web_server.VerifyRequest(
            contract=signed.to_dict(),
            producer_public_key=signer.identity.public_key,
            invocation_id=f"inv-{trace_id}",
        )
        with patch("integration_harness.TANTRAIntegrationHarness._run_keshav_analysis", return_value={"status": "SKIPPED", "live": False}), \
             patch("integration_harness.TANTRAIntegrationHarness._forward_to_prana", return_value={"status": "SKIPPED", "live": False}), \
             patch("integration_harness.TANTRAIntegrationHarness._anchor_to_vajra", return_value={"status": "SKIPPED", "live": False}):
            result = _run_async(web_server.verify_contract(req))

        assert result["flow_status"] == "COMPLETED"

        exec_entries = _run_async(web_server.query_execution_telemetry(trace_id=trace_id, authorization=None))
        assert exec_entries["count"] >= 1
        lin_entries = _run_async(web_server.query_contract_lineage_telemetry(trace_id=trace_id, authorization=None))
        assert lin_entries["count"] >= 1

    def test_telemetry_auth_enforcement_when_enabled(self, monkeypatch):
        monkeypatch.setattr(config, "TELEMETRY_AUTH_REQUIRED", True)
        monkeypatch.setattr(config, "INSIGHT_EXECUTION_TOKEN", "strict-telemetry-token")

        with pytest.raises(HTTPException) as exc_missing:
            web_server._verify_telemetry_auth(None)
        assert exc_missing.value.status_code == 401

        with pytest.raises(HTTPException) as exc_bad:
            web_server._verify_telemetry_auth("Bearer wrong-token")
        assert exc_bad.value.status_code == 403

        # Valid token succeeds
        web_server._verify_telemetry_auth("Bearer strict-telemetry-token")


# ---------------------------------------------------------------------------
# 3. Hardware Execution Metadata Accuracy
# ---------------------------------------------------------------------------

class TestHardwareMetadataAccuracy:

    def test_ibmq_mock_adapter_declares_local_simulator_not_live_hardware(self):
        adapter = IBMQMockHardwareAdapter(backend_name="ibm_brisbane_mock")
        record = adapter.get_provider_record()

        assert record.provider_type == "LOCAL_SIMULATOR"
        assert record.is_live_hardware is False
        assert record.is_local_simulator is True
        assert record.capabilities["hardware_access"] is False
        assert record.capabilities["simulated"] is True
        assert record.get_execution_classification() == ExecutionClassification.QUANTUM_LOCAL

    def test_ibmq_mock_execute_circuit_tags_envelope_as_simulated(self):
        adapter = IBMQMockHardwareAdapter(backend_name="ibm_brisbane_mock")
        qc = QuantumCircuit(2, 2)
        qc.h(0)
        qc.cx(0, 1)
        qc.measure([0, 1], [0, 1])

        envelope = adapter.execute_circuit(qc, shots=64)

        assert envelope["is_simulated"] is True
        assert envelope["hardware_access"] is False
        assert envelope["execution_classification"] == "QUANTUM_LOCAL"
        assert envelope["execution_path"] == "SIMULATED"
        assert envelope["execution_metadata"]["simulated"] is True
        assert envelope["execution_metadata"]["hardware_access"] is False

    def test_hardware_adapter_preserves_simulated_classification(self):
        mock_adapter = IBMQMockHardwareAdapter(backend_name="ibm_brisbane_mock")
        qc = QuantumCircuit(2, 2)
        qc.h(0)
        qc.cx(0, 1)
        qc.measure([0, 1], [0, 1])
        envelope = mock_adapter.execute_circuit(qc, shots=64)

        contract, adapter_trace = HardwareAdapter().adapt(envelope)
        assert contract.execution_constraints["is_simulated"] is True
        assert contract.execution_constraints["execution_path"] == "QUANTUM_LOCAL"
        assert contract.execution_constraints["hardware_arrival_provenance"] is False
        assert adapter_trace.adapter_type == "HardwareAdapter"

    def test_hardware_adapter_marks_real_hardware_envelope_as_quantum_live(self):
        real_envelope = {
            "job_id": "ibm-real-001",
            "provider": "IBM Quantum",
            "backend_device": "ibm_brisbane",
            "is_simulated": False,
            "hardware_access": True,
            "measured_distribution": {"00": 512, "11": 512},
            "error_noise_information": {"readout_error": 0.01},
        }
        contract, _ = HardwareAdapter().adapt(real_envelope)
        assert contract.execution_constraints["is_simulated"] is False
        assert contract.execution_constraints["execution_path"] == "QUANTUM_LIVE"
        assert contract.execution_constraints["hardware_arrival_provenance"] is True
