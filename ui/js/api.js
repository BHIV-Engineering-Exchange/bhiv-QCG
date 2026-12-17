/**
 * api.js — Shared QCG API Client Layer
 * Standard: SETU OS Architecture v6.0 / Gov-OS Core Compliance
 * Owned by Kanishk Singh (Integration Lead)
 */

const QCG_API = {
    baseUrl: window.location.origin,

    /**
     * Fetch list of available quantum backends (local simulators and IBM QPUs).
     */
    async getBackends() {
        try {
            const resp = await fetch(`${this.baseUrl}/quantum/backends`);
            if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${resp.statusText}`);
            return await resp.json();
        } catch (err) {
            console.error("Failed to fetch quantum backends:", err);
            // Graceful fallback
            return {
                count: 1,
                backends: [{
                    id: "qiskit-aer-local",
                    name: "aer_simulator",
                    provider: "Local Host (AerSimulator)",
                    num_qubits: 30,
                    is_simulator: true,
                    status: "AVAILABLE",
                    pending_jobs: 0,
                    basis_gates: ["h", "x", "y", "z", "cx", "cz", "rx", "ry", "rz"]
                }]
            };
        }
    },

    /**
     * Authoritative OpenQASM circuit validation against backend parser.
     */
    async validateCircuit(qasmPayload) {
        try {
            const resp = await fetch(`${this.baseUrl}/quantum/validate`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ qasm_payload: qasmPayload })
            });
            if (!resp.ok) {
                const errData = await resp.json().catch(() => ({}));
                return { valid: false, error: errData.detail || `HTTP ${resp.status}` };
            }
            return await resp.json();
        } catch (err) {
            return { valid: false, error: err.message };
        }
    },

    /**
     * Submit a quantum or hybrid workload to QCG.
     */
    async submitCircuit(payload) {
        try {
            const resp = await fetch(`${this.baseUrl}/hybrid/submit`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload)
            });
            if (!resp.ok) {
                const errData = await resp.json().catch(() => ({}));
                const blockedReason =
                    errData?.response?.orchestrator_result?.classified_result?.blocked_reason ||
                    errData?.response?.orchestrator_result?.routing_decision?.reason;
                throw new Error(
                    errData.detail ||
                    errData.message ||
                    errData.error ||
                    blockedReason ||
                    `HTTP ${resp.status}`
                );
            }
            return await resp.json();
        } catch (err) {
            console.error("Submission failed:", err);
            throw err;
        }
    },

    /**
     * Poll status of an asynchronous QPU job.
     */
    async pollJob(jobId) {
        try {
            const resp = await fetch(`${this.baseUrl}/quantum/jobs/${encodeURIComponent(jobId)}`);
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            return await resp.json();
        } catch (err) {
            console.error(`Failed to poll job ${jobId}:`, err);
            throw err;
        }
    },

    /**
     * Retrieve verifiable Merkle execution certificate for an execution ID.
     */
    async getCertificate(executionId) {
        try {
            const resp = await fetch(`${this.baseUrl}/evidence/certificate/${encodeURIComponent(executionId)}`);
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            return await resp.json();
        } catch (err) {
            console.error(`Failed to fetch certificate for ${executionId}:`, err);
            throw err;
        }
    },

    /**
     * Check gateway health.
     */
    async getHealth() {
        try {
            const resp = await fetch(`${this.baseUrl}/health`);
            return await resp.json();
        } catch (err) {
            return { status: "OFFLINE", error: err.message };
        }
    },

    /**
     * Fetch ICR PQC service health & supported algorithm inventory.
     */
    async getPQCHealth() {
        const resp = await fetch(`${this.baseUrl}/pqc/health`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || data.detail || `HTTP ${resp.status}`);
        return data;
    },

    /**
     * Execute full Q-SUTRA PQC vertical slice (ML-KEM-768 + ML-DSA/Hybrid + VAJRA envelope).
     */
    async runPQCWorkflow(payload) {
        const resp = await fetch(`${this.baseUrl}/pqc/workflow/demo`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            const msg = data.detail?.message || (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
            const err = new Error(msg || `HTTP ${resp.status}`);
            err.status = resp.status;
            err.detail = data.detail;
            throw err;
        }
        return data;
    },

    /**
     * Verify a PQC / Hybrid / Historical ECDSA signature via ICR.
     */
    async verifyPQCSignature(payload) {
        const resp = await fetch(`${this.baseUrl}/pqc/verify`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            const msg = data.detail?.message || JSON.stringify(data.detail || data);
            throw new Error(msg || `HTTP ${resp.status}`);
        }
        return data;
    },

    /**
     * Attempt keygen/sign against ICR (used for policy/downgrade validation).
     */
    async generatePQCKey(payload) {
        const resp = await fetch(`${this.baseUrl}/pqc/keys/generate`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            const err = new Error(data.detail?.message || JSON.stringify(data.detail || data));
            err.status = resp.status;
            err.detail = data.detail;
            throw err;
        }
        return data;
    },

    /**
     * Cyber-Kavach proxy endpoints (X-API-Key stays strictly server-side).
     */
    async getKavachHealth() {
        const resp = await fetch(`${this.baseUrl}/kavach/health`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || JSON.stringify(data.detail || data) || `HTTP ${resp.status}`);
        return data;
    },

    async getKavachPosture() {
        const resp = await fetch(`${this.baseUrl}/kavach/posture`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || JSON.stringify(data.detail || data) || `HTTP ${resp.status}`);
        return data;
    },

    async getKavachIncidents() {
        const resp = await fetch(`${this.baseUrl}/kavach/incidents`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || JSON.stringify(data.detail || data) || `HTTP ${resp.status}`);
        return data;
    },

    async verifyKavachEvidence() {
        const resp = await fetch(`${this.baseUrl}/kavach/evidence/verify`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || JSON.stringify(data.detail || data) || `HTTP ${resp.status}`);
        return data;
    },

    async exportKavachEvidence() {
        const resp = await fetch(`${this.baseUrl}/kavach/evidence/export`);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || JSON.stringify(data.detail || data) || `HTTP ${resp.status}`);
        return data;
    },

    async previewKavachEvent(payload) {
        const resp = await fetch(`${this.baseUrl}/kavach/events/preview`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || data.detail || `HTTP ${resp.status}`);
        return data;
    },

    async pushKavachEvent(payload) {
        const resp = await fetch(`${this.baseUrl}/kavach/events/push`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail?.message || JSON.stringify(data.detail || data) || `HTTP ${resp.status}`);
        return data;
    }
};

window.QCG_API = QCG_API;
