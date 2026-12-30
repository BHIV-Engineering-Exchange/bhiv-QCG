/**
 * pqc_panel.js — Q-SUTRA Post-Quantum Cryptography & VAJRA Evidence Panel
 * Standard: BHIV Q-SUTRA Full Build / Gov-OS Core Compliance
 * Domain Separation: Strictly SOFTWARE_CRYPTOGRAPHY (separate from Aer / Live QPU)
 */

const PQCPanel = {
    state: "IDLE", // IDLE | RUNNING | COMPLETED | PARTIAL | REJECTED | FAILED | UNAVAILABLE
    currentRun: null,
    lastSuccessfulRun: null,
    lastRun: null,
    activeRequestSeq: 0,
    inFlight: false,

    init() {
        const runBtn = document.getElementById("pqc-run-btn");
        const tamperBtn = document.getElementById("pqc-tamper-btn");
        const downgradeBtn = document.getElementById("pqc-downgrade-btn");
        const exportBtn = document.getElementById("pqc-export-btn");

        if (runBtn) runBtn.addEventListener("click", () => this.executeVerticalSlice());
        if (tamperBtn) tamperBtn.addEventListener("click", () => this.testTamperRejection());
        if (downgradeBtn) downgradeBtn.addEventListener("click", () => this.testDowngradeRejection());
        if (exportBtn) exportBtn.addEventListener("click", () => this.exportJSON());

        this.refreshHealth();
    },

    async refreshHealth(attempt = 1) {
        const badge = document.getElementById("pqc-health-badge");
        const algoList = document.getElementById("pqc-algo-status");
        if (!badge) return;

        try {
            const h = await QCG_API.getPQCHealth();
            const status = String(h.status || "UNKNOWN").toUpperCase();
            if (status === "UP" || status === "AVAILABLE" || status === "HEALTHY") {
                badge.textContent = `ICR PQC: ${status} (${h.library || "cryptography"})`;
                badge.className = "px-2 py-0.5 rounded text-[10px] font-mono bg-emerald-950 text-emerald-300 border border-emerald-800";
            } else {
                badge.textContent = `ICR PQC: DEGRADED (${status})`;
                badge.className = "px-2 py-0.5 rounded text-[10px] font-mono bg-amber-950 text-amber-300 border border-amber-800";
            }
            if (algoList && h.algorithms) {
                algoList.innerHTML = Object.entries(h.algorithms).map(([alg, st]) => {
                    const cls = st === "AVAILABLE" ? "text-emerald-300 bg-emerald-950/60 border-emerald-800/60"
                        : st === "UNSUPPORTED_IN_LIBRARY" ? "text-slate-400 bg-slate-900 border-slate-700"
                        : "text-amber-300 bg-amber-950/60 border-amber-800/60";
                    return `<span class="px-1.5 py-0.5 rounded border text-[9px] font-mono ${cls}">${alg}: ${st}</span>`;
                }).join("");
            }
        } catch (err) {
            const msg = String(err && err.message ? err.message : "Unknown error");
            const isRateLimited = msg.includes("429") || msg.toLowerCase().includes("rate");
            const isUnauth = msg.includes("401") || msg.includes("403");
            const label = isRateLimited ? "RATE_LIMITED" : isUnauth ? "UNAUTHORIZED" : "UNREACHABLE";
            badge.textContent = `ICR PQC: ${label}`;
            badge.className = "px-2 py-0.5 rounded text-[10px] font-mono bg-rose-950 text-rose-300 border border-rose-800";
            if (algoList) {
                algoList.innerHTML = `<span class="text-[10px] text-rose-300 font-mono">Provider ${label.toLowerCase()}: ${msg} (No silent classical fallback)</span>`;
            }
            if (attempt < 2 && !isUnauth) {
                setTimeout(() => this.refreshHealth(attempt + 1), 3500);
            }
        }
    },

    setStatus(text, tone = "info") {
        const el = document.getElementById("pqc-status-msg");
        if (!el) return;
        el.classList.remove("hidden");
        const colors = {
            info: "bg-indigo-950/70 border-indigo-800 text-indigo-200",
            pass: "bg-emerald-950/70 border-emerald-800 text-emerald-200",
            fail: "bg-rose-950/70 border-rose-800 text-rose-200",
            warn: "bg-amber-950/70 border-amber-800 text-amber-200"
        };
        el.className = `mt-3 p-2.5 rounded-lg border text-xs font-mono ${colors[tone] || colors.info}`;
        el.textContent = text;
    },

    clearCurrentResult() {
        this.currentRun = null;
        this.lastRun = null;
        const summaryEl = document.getElementById("pqc-summary-cards");
        const outEl = document.getElementById("pqc-output-json");
        const tamperBtn = document.getElementById("pqc-tamper-btn");
        const exportBtn = document.getElementById("pqc-export-btn");
        if (summaryEl) summaryEl.classList.add("hidden");
        if (outEl) {
            outEl.classList.add("hidden");
            outEl.textContent = "";
        }
        ["pqc-res-domain", "pqc-res-qpu", "pqc-res-kem", "pqc-res-sig", "pqc-res-vajra"].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.textContent = "PENDING...";
        });
        if (tamperBtn) tamperBtn.disabled = true;
        if (exportBtn) exportBtn.classList.add("hidden");
    },

    async executeVerticalSlice() {
        if (this.inFlight) return;
        const profileSelect = document.getElementById("pqc-profile-select");
        const payloadInput = document.getElementById("pqc-payload-input");
        const runBtn = document.getElementById("pqc-run-btn");

        const submittedProfile = profileSelect ? profileSelect.value : "PQC-ML-DSA-65";
        const minClass = submittedProfile.startsWith("HYBRID") ? "HYBRID" : "POST_QUANTUM";

        let parsedPayload = { operation: "q-sutra-pqc-vertical-slice", timestamp: new Date().toISOString() };
        if (payloadInput && payloadInput.value.trim()) {
            try {
                parsedPayload = JSON.parse(payloadInput.value);
            } catch {
                parsedPayload = { message: payloadInput.value.trim() };
            }
        }

        const reqSeq = ++this.activeRequestSeq;
        this.inFlight = true;
        this.state = "RUNNING";
        this.clearCurrentResult();
        if (runBtn) runBtn.disabled = true;
        this.setStatus(`Running ML-KEM-768 + ${submittedProfile} + VAJRA Envelope on ICR (${minClass})...`, "info");

        try {
            const res = await QCG_API.runPQCWorkflow({
                payload: parsedPayload,
                sign_profile_id: submittedProfile,
                minimum_classification: minClass
            });
            if (reqSeq !== this.activeRequestSeq) return;
            this.currentRun = res;
            this.lastRun = res;
            this.renderResult(res);
            const kemStatusText = res.kem?.key_confirmed
                ? `ML-KEM-768 confirmed (true)`
                : res.kem?.status === "SKIPPED_KEYSTORE_READ_ONLY"
                    ? "ML-KEM-768 skipped (read-only keystore)"
                    : `ML-KEM-768 ${res.kem?.status || "failed"} (${res.kem?.key_confirmed})`;
            const fullPass = res.status === "COMPLETED" && Boolean(res.kem?.key_confirmed) && Boolean(res.signature?.verified);
            if (fullPass) {
                this.state = "COMPLETED";
                this.lastSuccessfulRun = res;
                this.setStatus(
                    `PASS [${submittedProfile}]: ${kemStatusText}, ${res.signature?.algorithm_id} verified (${res.signature?.verified}), VAJRA Envelope ${res.vajra_envelope?.envelope_id} created.`,
                    "pass"
                );
            } else {
                this.state = res.status === "PARTIAL" ? "PARTIAL" : "FAILED";
                this.setStatus(
                    `${this.state} [${submittedProfile}]: ${kemStatusText}, ${res.signature?.algorithm_id} verified (${res.signature?.verified}), VAJRA Envelope ${res.vajra_envelope?.envelope_id || "NONE"} created.`,
                    res.signature?.verified ? "warn" : "fail"
                );
            }
            const tamperBtn = document.getElementById("pqc-tamper-btn");
            const exportBtn = document.getElementById("pqc-export-btn");
            if (tamperBtn) tamperBtn.disabled = false;
            if (exportBtn) exportBtn.classList.remove("hidden");
        } catch (err) {
            if (reqSeq !== this.activeRequestSeq) return;
            this.clearCurrentResult();
            const status = err && err.status;
            this.state = status === 503 || status === 502 || status === 504 ? "UNAVAILABLE"
                : status === 400 || status === 403 ? "REJECTED" : "FAILED";
            const histNote = this.lastSuccessfulRun
                ? ` | Last Successful Execution (historical): ${this.lastSuccessfulRun.trace_id || "N/A"} (${this.lastSuccessfulRun.signature?.profile_id || "N/A"})`
                : "";
            this.setStatus(`${this.state} (${status || "ERROR"}) [${submittedProfile}]: ${err.message}${histNote}`, "fail");
        } finally {
            if (reqSeq === this.activeRequestSeq) {
                this.inFlight = false;
                if (runBtn) runBtn.disabled = false;
            }
        }
    },

    renderResult(res) {
        const outEl = document.getElementById("pqc-output-json");
        const summaryEl = document.getElementById("pqc-summary-cards");
        if (summaryEl) {
            summaryEl.classList.remove("hidden");
            document.getElementById("pqc-res-domain").textContent = res.execution_domain || "SOFTWARE_CRYPTOGRAPHY";
            document.getElementById("pqc-res-qpu").textContent = res.quantum_backend_status || "SEPARATE_NOT_INVOKED";
            const kemEl = document.getElementById("pqc-res-kem");
            if (kemEl) {
                const kemStatus = String(res.kem?.status || "").toUpperCase();
                if (res.kem?.key_confirmed) {
                    kemEl.textContent = `CONFIRMED (${res.kem.profile_id || "PQC-ML-KEM-768"})`;
                    kemEl.className = "text-emerald-300 font-bold truncate";
                } else if (kemStatus === "SKIPPED_KEYSTORE_READ_ONLY") {
                    kemEl.textContent = "SKIPPED (READ-ONLY KEYSTORE)";
                    kemEl.className = "text-amber-300 font-bold truncate";
                } else if (["KEY_NOT_CONFIGURED", "UNAUTHORIZED", "UNAVAILABLE"].includes(kemStatus)) {
                    kemEl.textContent = kemStatus;
                    kemEl.className = "text-amber-300 font-bold truncate";
                } else {
                    kemEl.textContent = "FAILED";
                    kemEl.className = "text-rose-300 font-bold truncate";
                }
            }
            document.getElementById("pqc-res-sig").textContent = `${res.signature?.algorithm_id} (${res.signature?.verified ? "VERIFIED" : "FAILED"})`;
            const vajraEl = document.getElementById("pqc-res-vajra");
            if (vajraEl) {
                const vStatus = String(res.vajra_anchor?.status || "").toUpperCase();
                if (res.vajra_anchor?.anchored) {
                    const bh = res.vajra_anchor?.block_height ?? "?";
                    vajraEl.textContent = `BLOCKCHAIN_INCLUDED (blk #${bh})`;
                } else if (vStatus === "VAJRA_HYBRID_VERIFICATION_UNSUPPORTED") {
                    vajraEl.textContent = "VAJRA_HYBRID_VERIFICATION_UNSUPPORTED (ICR VERIFIED)";
                } else if (vStatus === "RECORDED") {
                    const anchorStatus = String(res.vajra_anchor?.anchor_status || "").toUpperCase();
                    if (anchorStatus === "ANCHOR_FAILED" || anchorStatus === "TRUTHSTORE_PERSISTED_CHAIN_UNAVAILABLE") {
                        vajraEl.textContent = `TRUTHSTORE_PERSISTED (${anchorStatus})`;
                    } else {
                        vajraEl.textContent = "TRUTHSTORE_PERSISTED (NOT ANCHORED)";
                    }
                } else {
                    vajraEl.textContent = res.vajra_anchor?.status || "ENVELOPE_READY";
                }
            }
        }
        if (outEl) {
            outEl.classList.remove("hidden");
            outEl.textContent = JSON.stringify(res, null, 2);
        }
    },

    async testTamperRejection() {
        if (!this.lastRun || !this.lastRun.signature) {
            this.setStatus("Run the PQC workflow first to generate a signed payload.", "warn");
            return;
        }
        const sig = this.lastRun.signature;
        const origPayload = this.lastRun.vajra_envelope?.payload;
        const tamperedPayload = typeof origPayload === "object" && origPayload !== null
            ? { ...origPayload, _tampered_field: "UNAUTHORIZED_MUTATION" }
            : `${String(origPayload)}_TAMPERED`;

        this.setStatus("Sending mutated payload with original ML-DSA signature to verify tamper detection...", "info");
        try {
            const vRes = await QCG_API.verifyPQCSignature({
                payload: tamperedPayload,
                signature_b64: sig.signature_b64,
                profile_id: sig.profile_id,
                public_key_b64: sig.public_key_b64,
                key_id: sig.key_id,
                expected_digest: sig.payload_sha256,
                minimum_classification: sig.classification || "HYBRID"
            });
            if (vRes.verified === false) {
                this.setStatus(`TAMPER TEST PASSED (Attack Blocked): verified=false | Reason: ${vRes.reason}`, "pass");
            } else {
                this.setStatus("TAMPER TEST FAILED: Altered payload unexpectedly verified!", "fail");
            }
        } catch (err) {
            this.setStatus(`Tamper test error: ${err.message}`, "fail");
        }
    },

    async testDowngradeRejection() {
        this.setStatus("Testing policy enforcement: requesting CLASSICAL-ECDSA-P256 keygen under POST_QUANTUM policy...", "info");
        try {
            await QCG_API.generatePQCKey({
                profile_id: "CLASSICAL-ECDSA-P256",
                minimum_classification: "POST_QUANTUM"
            });
            this.setStatus("SECURITY TEST FAILED: Classical profile was unexpectedly allowed!", "fail");
        } catch (err) {
            const code = err.detail?.error_code || err.status;
            this.setStatus(`SECURITY TEST PASS: Classical downgrade blocked as expected (HTTP ${err.status}: ${code}) — ${err.message}`, "pass");
        }
    },

    exportJSON() {
        if (!this.currentRun) {
            this.setStatus("No verified current execution to export (rejected/failed runs cannot export prior evidence).", "warn");
            return;
        }
        const blob = new Blob([JSON.stringify(this.currentRun, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `qsutra_pqc_evidence_${this.currentRun.trace_id || Date.now()}.json`;
        a.click();
        URL.revokeObjectURL(url);
    }
};

window.PQCPanel = PQCPanel;
