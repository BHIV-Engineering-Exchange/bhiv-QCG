"""Sidecar persistence and policy-governed ICR ML-DSA-65 signing for QCG execution evidence.

Preserves ExecutionRecord / verify_execution() and historical ECDSA-P256 certificates
while binding actual quantum execution evidence (execution_id, trace_id, merkle_root,
result_hash, backend, counts) to ICR ML-DSA-65 envelopes when policy or caller requests it.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Callable, Dict, Optional

from fastapi import HTTPException

import config

_SIDECAR_LOCK = threading.Lock()


def _sidecar_path() -> str:
    ledger_path = getattr(config, "EVIDENCE_LEDGER_PATH", "evidence_ledger.json") or "evidence_ledger.json"
    base_dir = os.path.dirname(os.path.abspath(ledger_path))
    return os.path.join(base_dir, "pqc_evidence_sidecar.json")


def _load_sidecar() -> Dict[str, Any]:
    path = _sidecar_path()
    if not os.path.exists(path):
        return {"by_id": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("by_id"), dict):
                return data
    except Exception:
        pass
    return {"by_id": {}}


def _save_sidecar(data: Dict[str, Any]) -> None:
    path = _sidecar_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, path)


def load_pqc_evidence_for_record(record: Any) -> Dict[str, Any]:
    """Retrieve persisted ML-DSA-65 envelope for an ExecutionRecord, or return historical marker."""
    with _SIDECAR_LOCK:
        data = _load_sidecar().get("by_id", {})
        for key in (
            getattr(record, "execution_id", None),
            getattr(record, "trace_id", None),
            f"qcg-exec-{str(getattr(record, 'trace_id', ''))[:8]}",
        ):
            if key and key in data:
                return data[key]
    return {"status": "NOT_SIGNED", "historical_classical": True}


def attach_pqc_execution_evidence(
    inv_result: Dict[str, Any],
    ledger: Any,
    *,
    execution_options: Optional[Dict[str, Any]] = None,
    pqc_client_fn: Callable[[], Any],
) -> Dict[str, Any]:
    """Optionally sign actual quantum execution evidence via ICR ML-DSA-65 and persist sidecar."""
    policy = getattr(config, "PQC_EVIDENCE_POLICY", "on_request").lower()
    opts = execution_options or {}
    explicit_req = bool(opts.get("pqc_sign", False))
    trust_req = getattr(config, "QUANTUM_TRUST_LEVEL", "CLASSICAL").upper() in ("POST_QUANTUM", "HYBRID")

    if policy == "off":
        return inv_result
    if policy == "on_request" and not (explicit_req or trust_req):
        return inv_result
    if not getattr(config, "ICR_PQC_ENABLED", True):
        if policy == "required":
            raise HTTPException(status_code=503, detail="PQC evidence signing required but ICR PQC is disabled")
        inv_result.setdefault("evidence", {})["pqc_status"] = "DISABLED"
        return inv_result

    resp = inv_result.get("response") or {}
    orch_res = resp.get("orchestrator_result") or {}
    clf = orch_res.get("classified_result") or {}
    r_payload = clf.get("result_payload") or {}
    ev = inv_result.get("evidence") or {}
    trace_id = str(ev.get("trace_id") or inv_result.get("invocation_id") or "")
    exec_id = f"qcg-exec-{trace_id[:8]}" if trace_id else ""

    canonical_evidence = {
        "execution_id": exec_id,
        "trace_id": trace_id,
        "merkle_root": ev.get("merkle_root", ""),
        "evidence_chain_head": ev.get("evidence_chain_head", ""),
        "result_hash": resp.get("result_hash", ""),
        "classification": ev.get("classification", ""),
        "execution_path": ev.get("execution_path", ""),
        "backend": r_payload.get("provider") or clf.get("provider_id", ""),
        "counts": r_payload.get("counts", {}),
    }

    try:
        client = pqc_client_fn()
        key_id = getattr(config, "ICR_PQC_SIGNING_KEY_ID", "") or None
        if not key_id:
            key_info = client.generate_key(profile_id="PQC-ML-DSA-65", minimum_classification="POST_QUANTUM")
            key_id = key_info["key_id"]
        envelope = client.evidence_envelope(
            key_id=key_id,
            payload=canonical_evidence,
            previous_evidence_hash=getattr(ledger, "_current_head", None),
            prior_chain_hashes=list(getattr(ledger, "_evidence_hashes", []) or []),
            profile_id="PQC-ML-DSA-65",
            minimum_classification="HYBRID",
            trace_id=trace_id or None,
        )
        pqc_summary = {
            "status": "SIGNED",
            "algorithm_id": envelope.get("algorithm_id", "ML-DSA-65"),
            "profile_id": envelope.get("profile_id", "PQC-ML-DSA-65"),
            "envelope_id": envelope.get("envelope_id"),
            "public_key_id": envelope.get("public_key_id"),
            "canonical_digest": envelope.get("canonical_digest"),
            "signature_b64": envelope.get("signature_b64"),
            "public_key_b64": envelope.get("public_key_b64"),
            "chain_hash": envelope.get("chain_hash"),
            "merkle_root": envelope.get("merkle_root"),
            "bound_execution_id": exec_id,
        }
        with _SIDECAR_LOCK:
            store = _load_sidecar()
            for k in (exec_id, trace_id):
                if k:
                    store["by_id"][k] = pqc_summary
            _save_sidecar(store)
        ev["pqc_status"] = "SIGNED"
        ev["pqc_envelope_id"] = envelope.get("envelope_id")
        ev["pqc_key_id"] = envelope.get("public_key_id")
        ev["pqc_canonical_digest"] = envelope.get("canonical_digest")
        inv_result["evidence"] = ev
    except Exception as exc:
        if policy == "required":
            raise HTTPException(status_code=503, detail=f"Mandatory PQC execution evidence signing failed: {exc}") from exc
        ev["pqc_status"] = "UNAVAILABLE"
        ev["pqc_error"] = str(exc)
        inv_result["evidence"] = ev

    return inv_result
