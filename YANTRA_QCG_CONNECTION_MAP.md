# YANTRA ↔ QCG Connection Map & Capability Register

**Mandate:** YANTRA Team Execution Mandate (Version 1.0 | 01 January 2027) — Section 5.D, 6, 9, and 12  
**Workstream Owner:** Kanishk (Quantum / Future-Compute & QCG Connection)  
**Authoritative Gateway:** `bhiv-QCG` (`https://qsutra.blackholeinfiverse.com`)  
**Repository / Branch / Commit:** `BHIV-Engineering-Exchange/bhiv-QCG` (`main` @ `26ed8dd`)  
**Status Date:** 2027-01-02  

---

## 1. Purpose & Authority Boundary
This document maps the **Quantum / Future-Compute** and **QCG / Quantum Bridge** touchpoints required by the YANTRA mandate using verified capabilities in `bhiv-QCG`.

* **Classical-First & Honest Labeling Rule:** `bhiv-QCG` never implies local physical quantum hardware, never routes `requires_live_hardware=true` requests to a simulator, and never masks blocked hardware requests as simulated success.
* **No Parallel Executor:** All quantum/hybrid requests route through TANTRA-compatible QCG contracts (`/hybrid/submit`, `/hybrid/dispatch`, `/capabilities`), with VAJRA and Cyber-Kavach handling provenance and `HUMAN_GOVERNED` security correlation.

---

## 2. Capability Maturity & Honesty Classification (Section 5.D & 8)

| Capability | QCG Endpoint / Module | Classification | Verified Current State |
| :--- | :--- | :--- | :--- |
| **Quantum Circuit Simulation (`aer_simulator`)** | `GET /quantum/backends`, `POST /hybrid/submit` | **SIMULATED** | Active (`30` qubits, `AVAILABLE`, Qiskit Aer). Explicitly tagged `QUANTUM_LOCAL` / `SIMULATOR`. |
| **Physical IBM Quantum Hardware (QPU)** | `GET /quantum/backends`, `ibmq_hardware_adapter.py` | **EXTERNALLY ACCESSIBLE / GATED** | `BLOCKED_MQR_01` when `QISKIT_IBM_TOKEN` is unset. Requests with `requires_live_hardware=true` fail closed with **HTTP `503` (`BLOCKED`)**. |
| **OpenQASM 3.0 / 2.0 Validation** | `POST /quantum/validate` | **ACTUAL (Software AST)** | Parses OpenQASM 3.0 / 2.0 via Qiskit AST; returns qubit/depth/gate metrics (`200`) or fails closed (`422`). |
| **Hybrid Routing & Classical Fallback** | `workload_router.py`, `hybrid_runtime_orchestrator.py` | **ACTUAL** | Routes to `FALLBACK` (`CLASSICAL`) only when `classical_fallback_acceptable=true`; otherwise returns **HTTP `503` (`FAILED` / `BLOCKED`)**. |
| **Execution Provenance & Certificates** | `evidence_ledger.py`, `GET /evidence/certificate/{execution_id}` | **ACTUAL (Cryptographic)** | SHA-256 hash chain, Merkle root, ECDSA P-256 certificate, cross-worker synced via `evidence_ledger.json`. |
| **Post-Quantum Cryptography (ICR Service)** | `pqc_client.py`, `/pqc/*`, `/qcg/pqc/*` | **ACTUAL (`SOFTWARE_CRYPTOGRAPHY`)** | `ML-KEM-768`, `ML-DSA-65`, `HYBRID-ECDSA-P256-ML-DSA-65` (`qpu_dependency: false`). Blocks classical keygen/sign downgrade (`403`). |
| **VAJRA Ledger Anchoring** | `vajra_client.py` → `https://vajra.blackholeinfiverse.com` | **ACTUAL (Integrated Live)** | Anchors provenance via Bearer `VAJRA_TANTRA_SECRET` (`RECORDED`, `HTTP 200`). |
| **Cyber-Kavach Security Correlation** | `kavach_client.py`, `/kavach/*` → `https://kavach.blackholeinfiverse.com` | **ACTUAL (Integrated Live)** | Server-side `X-API-Key` proxy; Canonical Security Event `v1.0.0`; `HUMAN_GOVERNED` (no autonomous blocking). |
| **SAMACHAR Scientific/Quantum Ingestion** | `bhiv-News-Ai` (`quantum_bridge/`) → Q-Sutra + `/kavach/samachar/forward` | **SIMULATED / INTEGRATED** | Classical-first client calling Q-Sutra; honors `503 BLOCKED` without silent fallback. |
| **Physical AI / Robotics / Edge ↔ QCG (Suraj)** | — | **UNVERIFIED / PENDING OWNER INPUT** | Repo, runtime, and QCG workload requirements not yet provided by owner. |
| **AVGC / XR ↔ QCG (Yaseen)** | — | **UNVERIFIED / PENDING OWNER INPUT** | Repo, runtime, and QCG workload requirements not yet provided by owner. |
| **Gaming / Simulation ↔ QCG (Moksh)** | — | **UNVERIFIED / PENDING OWNER INPUT** | Repo, runtime, and QCG workload requirements not yet provided by owner. |

---

## 3. Quantum Input / Output Contracts & Provenance (Section 5.D)

### 3.1 Circuit Validation (`POST /quantum/validate`)
* **Input:** `{"qasm_payload": "<OpenQASM 3.0 or 2.0>", "circuit_format": "OPENQASM_3"}`
* **Success (`200 OK`):** `valid`, `format`, `num_qubits`, `circuit_depth`, `total_gates`, `two_qubit_gates`, `two_qubit_ratio_percent`, `gate_counts`
* **Failure (`422`):** Rejects empty or invalid OpenQASM syntax before execution.

### 3.2 Workload Execution (`POST /hybrid/submit` & `POST /hybrid/dispatch`)
* **Input (`HybridSubmitRequest`):**
  * `workload` (`workload_id`, optional `qasm_payload`, `shots`), `workload_type`, `problem_size`, `shots`, `target_backend`, `is_qubo_compatible`, `requires_entanglement`, `requires_live_hardware`, `classical_fallback_acceptable`
* **Output (`InvocationResult`):**
  * `invocation_id`, `service_id`, `operation`, `status` (`"SUCCESS"` or `"FAILED"`), `duration_ms`, `trust_method`
  * `response`: `classification` (`QUANTUM_LOCAL` / `QUANTUM_SIMULATED` / `QUANTUM_LIVE` / `CLASSICAL`), `execution_path` (`LOCAL` / `FALLBACK` / `BLOCKED`), `provider_id`, `confidence`, `result_hash`, `orchestrator_result` (contains measurement `counts`)
  * `evidence`: `trace_id`, `merkle_root`, `evidence_chain_head`, `classification`, `execution_path`
  * `error`: populated with `blocked_reason` on HTTP `503` (`BLOCKED` / `ERROR`).

### 3.3 Provenance Certificate (`GET /evidence/certificate/{execution_id}`)
* Accepts `execution_id`, `trace_id`, or `qcg-exec-{trace_id[:8]}`.
* Returns the `ExecutionRecord`, Merkle root proof, `chain_integrity` checks, and ECDSA P-256 signature.

---

## 4. Partner Integration Map (Mandate Section 6)

| Partner | Required YANTRA Role | QCG Touchpoint |
| :--- | :--- | :--- |
| **TANTRA / Workflow Executor** | Capability discovery & governed routing | `GET /capabilities`, `POST /hybrid/dispatch` |
| **MANTRA / MITRA / Studio UI** | Human-facing setup, monitoring & approval | `https://qsutra.blackholeinfiverse.com/studio/` (zero secrets in browser) |
| **SAMACHAR / GUPTACHAR** | Scientific/quantum & telemetry ingestion | Samachar `QuantumBridge` → `https://qsutra.blackholeinfiverse.com` + `POST /kavach/samachar/forward` |
| **VAJRA / KAVACH** | Identity, signing, integrity & security posture | `vajra_client.py` (`VAJRA_TANTRA_SECRET`), `/kavach/*` (`QCG_KAVACH_API_KEY`, `HUMAN_GOVERNED`) |
| **MDU / Bucket / MASTERDB** | Canonical schemas, lineage & evidence storage | `evidence_ledger.py`, `replay_registry.json`, `bucket_client.py` |
| **PRAVAH / InsightFlow / PRANA** | Health telemetry & observability (non-authoritative) | `GET /health/live`, `GET /metrics`, `GET /metrics/json`, `/telemetry/*` |

---

## 5. 24-Hour Workstream Inventory, Dependencies & Blockers (Section 12)

| Workstream | Owner | Repo / Runtime | QCG Touchpoint Status | Missing Input / Blocker |
| :--- | :--- | :--- | :--- | :--- |
| **Quantum / QCG Gateway** | **Kanishk** | `BHIV-Engineering-Exchange/bhiv-QCG` (`main` @ `26ed8dd`) — Live on VM | **ACTIVE (SIMULATED + PQC + VAJRA + KAVACH)** | `QISKIT_IBM_TOKEN` unset → physical IBM QPU stays `BLOCKED_MQR_01`. |
| **Physical AI / Robotics / Edge** | **Suraj** | *Unconfirmed* | **PENDING OWNER INPUT** | Awaiting repo link and `A/B/C` classification (workload vs. telemetry-only vs. `PLANNED`). |
| **AVGC / XR / Immersive** | **Yaseen** | *Unconfirmed* | **PENDING OWNER INPUT** | Awaiting repo link and `A/B/C` classification. |
| **Gaming / Simulation** | **Moksh** | *Unconfirmed* | **PENDING OWNER INPUT** | Awaiting repo link, gaming/simulation boundary vs. Kanishk, and `A/B/C` classification. |

### Top Safety & Security Blockers
1. **No Physical QPU Access (`BLOCKED_MQR_01`):** Only `aer_simulator` (30Q) is available live; hardware-only calls fail closed (`HTTP 503`).
2. **External Workstream Silence Risk:** Suraj, Yaseen, and Moksh's repos/contracts are unverified; marked `PENDING OWNER INPUT / PLANNED` until confirmed so no unverified integration is claimed.
3. **Simulation vs. Physical Separation:** All YANTRA digital-twin/simulation outputs routed through QCG remain explicitly tagged `SIMULATED` (`QUANTUM_LOCAL`) and must not be represented as physical hardware validation.

---

## 6. Feasibility, Evidence & Rollback Register (Section 8, 9, 10)
* **Verification Evidence:**
  * Live endpoints verified on `https://qsutra.blackholeinfiverse.com` (`/studio/`, `/health/live`, `/quantum/backends`, `/pqc/workflow/demo`, `/kavach/health`).
  * Regression suites in repo: `tests/test_p0_routing_fixes.py`, `tests/test_pqc_vajra_contracts.py`, `tests/test_kavach_integration.py`, `tests/test_qcg_pqc_integration.py`, and `tests/test_evidence_ledger_sync.py`.
* **Prohibited Shortcuts Enforced:**
  * Invalid OpenQASM rejected (`422`); classical PQC downgrade rejected (`403`); missing hardware with `requires_live_hardware=true` blocked (`503`); browser holds zero API keys.
* **Rollback:** Revert to prior `main` commit and trigger `.github/workflows/cicd.yml` auto-deploy to restore previous Docker image `bhiv/qcg:<sha>`.
