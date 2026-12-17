/**
 * kavach_panel.js — Cyber-Kavach Security Posture & Incident Correlation Panel
 * Standard: BHIV Q-SUTRA Full Build / Cyber-Kavach v1.1 Contract
 * Security: Never holds X-API-Key in browser; all calls go through server-side proxy.
 */

const KavachPanel = {
    init() {
        const refreshBtn = document.getElementById("kavach-refresh-btn");
        const exportBtn = document.getElementById("kavach-export-btn");
        const previewBtn = document.getElementById("kavach-preview-btn");
        const pushBtn = document.getElementById("kavach-push-btn");
        const verifyBtn = document.getElementById("kavach-verify-btn");

        if (refreshBtn) refreshBtn.addEventListener("click", () => this.refreshAll());
        if (exportBtn) exportBtn.addEventListener("click", () => this.exportLog());
        if (previewBtn) previewBtn.addEventListener("click", () => this.previewLastPQC());
        if (pushBtn) pushBtn.addEventListener("click", () => this.pushLastPQC());
        if (verifyBtn) verifyBtn.addEventListener("click", () => this.verifyChain());

        this.refreshHealth();
    },

    setStatus(text, tone = "info") {
        const el = document.getElementById("kavach-status-msg");
        if (!el) return;
        el.classList.remove("hidden");
        const colors = {
            info: "bg-cyan-950/70 border-cyan-800 text-cyan-200",
            pass: "bg-emerald-950/70 border-emerald-800 text-emerald-200",
            fail: "bg-rose-950/70 border-rose-800 text-rose-200",
            warn: "bg-amber-950/70 border-amber-800 text-amber-200"
        };
        el.className = `p-2.5 rounded-lg border text-xs font-mono ${colors[tone] || colors.info}`;
        el.textContent = text;
    },

    setOutput(data) {
        const out = document.getElementById("kavach-output-json");
        if (out) {
            out.textContent = typeof data === "string" ? data : JSON.stringify(data, null, 2);
        }
    },

    async refreshHealth() {
        const badge = document.getElementById("kavach-health-badge");
        if (!badge) return;
        try {
            const h = await QCG_API.getKavachHealth();
            const ready = h.readiness?.ready;
            const respReady = h.readiness?.response_ready;
            badge.textContent = `KAVACH: ${ready ? "READY" : "DEGRADED"} (auto-block=${respReady ? "ON" : "OFF"})`;
            badge.className = ready
                ? "px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-950 text-emerald-300 border border-emerald-800"
                : "px-2 py-0.5 rounded text-[10px] font-mono bg-amber-950 text-amber-300 border border-amber-800";
        } catch (err) {
            badge.textContent = "KAVACH: UNREACHABLE";
            badge.className = "px-2 py-0.5 rounded text-[10px] font-mono bg-rose-950 text-rose-300 border border-rose-800";
        }
    },

    async refreshAll() {
        this.setStatus("Querying Cyber-Kavach posture & incidents...", "info");
        try {
            const [posture, incidents] = await Promise.all([
                QCG_API.getKavachPosture(),
                QCG_API.getKavachIncidents()
            ]);
            const box = document.getElementById("kavach-posture-summary");
            if (box) {
                const incList = Array.isArray(incidents) ? incidents : (incidents.incidents || []);
                box.innerHTML = `
                    <div>Incidents: <strong class="text-cyan-300">${incList.length}</strong></div>
                    <div>Posture Keys: <strong class="text-emerald-300">${Object.keys(posture || {}).length}</strong></div>
                    <div class="text-[10px] text-slate-400 mt-1">All responses human-governed.</div>
                `;
            }
            this.setOutput({ posture, incidents });
            this.setStatus("Loaded Cyber-Kavach posture & incidents.", "pass");
        } catch (err) {
            this.setStatus(`Cyber-Kavach query failed: ${err.message}`, "fail");
        }
    },

    _buildRequestFromLastRun() {
        const last = window.PQCPanel && window.PQCPanel.lastRun;
        if (!last) {
            return {
                envelope: {
                    envelope_id: "sample-vajra-pqc-envelope",
                    schema_version: "2.1.0-pqc-adapter",
                    trace_id: "qsutra-sample-trace",
                    execution_domain: "SOFTWARE_CRYPTOGRAPHY",
                    algorithm_id: "ML-DSA-65",
                    profile_id: "PQC-ML-DSA-65",
                    profile_version: "1.0.0",
                    public_key_id: "pk-sample-01",
                    signature_type: "ML-DSA-65",
                    verification_outcome: "VERIFIED",
                    merkle_root: "0".repeat(64),
                    chain_hash: "0".repeat(64)
                },
                signature_info: { algorithm_id: "ML-DSA-65", profile_id: "PQC-ML-DSA-65" },
                outcome_kind: "VERIFIED",
                trace_id: "qsutra-sample-trace"
            };
        }
        return {
            envelope: last.vajra_envelope || {},
            signature_info: last.signature || {},
            outcome_kind: last.signature?.verified ? "VERIFIED" : "SIGNATURE_INVALID",
            trace_id: last.trace_id
        };
    },

    async previewLastPQC() {
        try {
            const payload = this._buildRequestFromLastRun();
            const preview = await QCG_API.previewKavachEvent(payload);
            this.setOutput(preview);
            this.setStatus("Generated Canonical Security Event v1.0.0 preview (not pushed to live log).", "info");
        } catch (err) {
            this.setStatus(`Preview error: ${err.message}`, "fail");
        }
    },

    async pushLastPQC() {
        if (!window.PQCPanel || !window.PQCPanel.lastRun) {
            this.setStatus("Run the Section 4 PQC workflow first before pushing a real event to Cyber-Kavach.", "warn");
            return;
        }
        this.setStatus("Pushing Canonical Security Event v1.0.0 to Cyber-Kavach...", "info");
        try {
            const res = await QCG_API.pushKavachEvent(this._buildRequestFromLastRun());
            this.setOutput(res);
            this.setStatus(`Event pushed to Cyber-Kavach (event_id=${res.event?.event_id}).`, "pass");
        } catch (err) {
            this.setStatus(`Push failed: ${err.message}`, "fail");
        }
    },

    async verifyChain() {
        this.setStatus("Verifying Cyber-Kavach hash-chain integrity...", "info");
        try {
            const res = await QCG_API.verifyKavachEvidence();
            this.setOutput(res);
            this.setStatus("Hash-chain verification response received.", "pass");
        } catch (err) {
            this.setStatus(`Verify failed: ${err.message}`, "fail");
        }
    },

    async exportLog() {
        try {
            const data = await QCG_API.exportKavachEvidence();
            this.setOutput(data);
            const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = `kavach_evidence_export_${Date.now()}.json`;
            a.click();
            URL.revokeObjectURL(url);
            this.setStatus("Exported Cyber-Kavach evidence JSON.", "pass");
        } catch (err) {
            this.setStatus(`Export failed: ${err.message}`, "fail");
        }
    }
};

window.KavachPanel = KavachPanel;
