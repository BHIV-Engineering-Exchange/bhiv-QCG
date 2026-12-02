# ICR Integration Contract & Resolution Summary (`EXT-QCG-01`)

**Date**: 2026-12-01  
**Repositories**: `bhiv-QCG` (`QCG_task1`) ↔ `Insight Constitutional Runtime (ICR)`  
**Status**: **IMPLEMENTED & VERIFIED**

---

## 1. Confirmation Responses to ICR Team

### Q1. Which authentication contract should ICR and the SDK follow?
**Canonical Contract: Option A (Bearer Execution Token + Optional Asymmetric Service Headers)**
- [`SDKAuthenticator`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/sdk_auth.py) and [`PlatformCapabilitySDK`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/platform_capability_sdk.py) now support **Bearer execution-token authentication** via:
  1. Explicit constructor argument: `PlatformCapabilitySDK(..., execution_token="<token>")` / `SDKAuthenticator(..., execution_token="<token>")` or per-call `invoke_capability(..., execution_token="<token>")`
  2. Environment variable / config: `INSIGHT_EXECUTION_TOKEN` (defined in [`config.py`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/config.py) and [`.env.example`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/.env.example))
- Outgoing SDK requests attach `Authorization: Bearer <token>` while retaining the existing asymmetric `X-Service-ID`, `X-Service-Signature`, `X-Service-PublicKey`, and `X-Trust-Level` headers for backward compatibility.

### Q2. What are the canonical QCG telemetry and verification endpoints?
Both standalone [`web_server.py`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/web_server.py) and mounted [`render_app.py`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/render_app.py) (`app.mount("/qcg", qcg_app)`) now support the canonical `/qcg/*` routes as well as unprefixed aliases:

| Endpoint (Standalone / Mounted) | Methods | Purpose | Request / Response Schema |
| :--- | :---: | :--- | :--- |
| `/qcg/verify` & `/verify` | `POST` | Contract verification & replay/trust/consensus flow; also records `execution` and `contract_lineage` traces | `VerifyRequest` (`contract`, `producer_public_key`, or SDK envelope) → pipeline verdict dict |
| `/qcg/telemetry/execution` & `/telemetry/execution` | `POST`, `GET` | Record or query `execution` trace entries (`?trace_id=...` or `/{trace_id}`) | `ExecutionTelemetryPayload` (`trace_id`, `contract_hash`, `ack`, `runtime_hash`, `confidence`) |
| `/qcg/telemetry/contract_lineage` & `/telemetry/contract_lineage` | `POST`, `GET` | Record or query `contract_lineage` entries (`?trace_id=...` or `/{trace_id}`) | `ContractLineageTelemetryPayload` (`trace_id`, `contract_version`, `producer_type`, `governance_decisions`, `final_ack`) |
| `/qcg/telemetry/adapter_trace` & `/telemetry/adapter_trace` | `POST`, `GET` | Record or query `adapter` trace entries (`?trace_id=...` or `/{trace_id}`) | `AdapterTraceTelemetryPayload` (`trace_id`, `adapter_type`, `producer_type`, `input_hash`, `output_hash`) |
| `/qcg/telemetry/metrics` & `/telemetry/metrics` | `GET` | Runtime metric summary | JSON summary |
| `/qcg/telemetry/traces/{trace_id}` & `/telemetry/traces/{trace_id}` | `GET` | OpenTelemetry-style spans by `trace_id` | `{"spans": [...]}` |

**Telemetry Authentication Requirement**:
- Controlled by `QCG_TELEMETRY_AUTH_REQUIRED` (default `false` for frictionless local/test integration).
- When `QCG_TELEMETRY_AUTH_REQUIRED=true`, callers must pass `Authorization: Bearer <INSIGHT_EXECUTION_TOKEN>` (returns `401` if missing, `403` if mismatched).

### Q3. Can the SDK and endpoint corrections be implemented and verified in the QCG repository?
**Yes — implemented and verified.**
- Verified via [`tests/test_icr_integration_alignment.py`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/tests/test_icr_integration_alignment.py), [`tests/test_sdk_capability.py`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/tests/test_sdk_capability.py), and [`tests/test_e2e_sdk_federation.py`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/tests/test_e2e_sdk_federation.py).

### Q4. Can the hardware adapter metadata be corrected to reflect actual execution?
**Yes — corrected.**
- [`IBMQMockHardwareAdapter.get_provider_record()`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/ibmq_hardware_adapter.py) now declares:
  - `provider_type="LOCAL_SIMULATOR"` (mapping to `ExecutionClassification.QUANTUM_LOCAL`)
  - `capabilities={"hardware_access": False, "simulated": True, "simulator_backend": "AerSimulator", ...}`
- [`IBMQMockHardwareAdapter.execute_circuit()`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/ibmq_hardware_adapter.py) tags envelopes with `is_simulated=True`, `hardware_access=False`, `execution_classification="QUANTUM_LOCAL"`, and `execution_path="SIMULATED"`.
- [`HardwareAdapter.adapt()`](file:///c:/Users/PRITESH/Desktop/QCG/QCG_task1/adapters.py) respects `is_simulated` / `hardware_access` and sets `execution_path="QUANTUM_LOCAL"` and `hardware_arrival_provenance=False` for simulated envelopes (only marking `QUANTUM_LIVE` when an envelope declares `is_simulated=False` and `hardware_access=True`).
