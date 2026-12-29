"""
pqc_client.py — Live Client for Insight Constitutional Runtime (ICR) PQC Service

Connects QCG (Quantum Communication Gateway) to the BHIV Q-SUTRA Post-Quantum
Cryptography service hosted on Insight-Constitutional-Runtime (ICR):
  - GET  /api/v1/pqc/health
  - GET  /api/v1/pqc/capabilities
  - POST /api/v1/pqc/keys/generate
  - POST /api/v1/pqc/kem/encapsulate
  - POST /api/v1/pqc/kem/decapsulate
  - POST /api/v1/pqc/kem/confirm
  - POST /api/v1/pqc/sign
  - POST /api/v1/pqc/verify
  - POST /api/v1/pqc/evidence/envelope

Authentication:
  Uses SDKAuthenticator (Mode B asymmetric X-Service-* headers + Mode A
  Authorization: Bearer <INSIGHT_EXECUTION_TOKEN> when configured).

Security & Governance Invariants:
  - Execution domain is strictly SOFTWARE_CRYPTOGRAPHY (qpu_dependency=False).
  - Never falls back silently to classical crypto on error or downgrade rejection.
  - Private keys and shared secrets remain server-side on ICR and are never stored
    or logged by QCG.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional

import config
from node_identity import NodeSigner
from quantum_trust_provider import TRUST_CLASSICAL, KeyPairResult
from sdk_auth import SDKAuthenticator

logger = logging.getLogger("qcg.pqc_client")


def _redact_secrets(text: str, *secrets: Optional[str]) -> str:
    """Redact Bearer tokens and explicit secret values from error strings."""
    if not text:
        return text
    cleaned = re.sub(r"(?i)Bearer\s+[A-Za-z0-9\-._~+/]+=*", "Bearer ***REDACTED***", text)
    for sec in secrets:
        if sec and len(sec) >= 4:
            cleaned = cleaned.replace(sec, "***REDACTED***")
    return cleaned


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    """Parse Retry-After header (seconds or HTTP-date), clamped to [0, 300]."""
    if not value:
        return None
    raw = str(value).strip()
    try:
        secs = float(raw)
        if secs < 0:
            return 0.0
        return min(secs, 300.0)
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        if delta < 0:
            return 0.0
        return min(delta, 300.0)
    except (TypeError, ValueError, OverflowError):
        return None


class ICRPQCError(Exception):
    """Fail-closed exception carrying upstream HTTP status and structured detail."""

    def __init__(self, status_code: int, detail: Any):
        self.status_code = status_code
        self.detail = detail
        msg = detail.get("message") if isinstance(detail, dict) else str(detail)
        super().__init__(f"ICR PQC Error ({status_code}): {msg}")


class ICRPQCClient:
    """HTTP client for the Insight-Constitutional-Runtime PQC endpoints."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[int] = None,
        service_id: Optional[str] = None,
        execution_token: Optional[str] = None,
        key_path: Optional[str] = None,
    ):
        resolved_url = base_url or getattr(
            config, "ICR_PQC_API_URL", "https://insight-constitutional-runtime.onrender.com"
        )
        self.base_url = resolved_url.rstrip("/")
        self.timeout = timeout if timeout is not None else getattr(config, "ICR_PQC_TIMEOUT_SECONDS", 25)

        resolved_key_path = key_path or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), ".qcg_pqc_key.pem"
        )
        signer = NodeSigner("QCG-SUTRA-INIT", "QUANTUM", key_path=resolved_key_path)
        pub_bytes = bytes.fromhex(signer.public_key_hex)
        if service_id:
            resolved_service_id = service_id
        else:
            fp = hashlib.sha256(pub_bytes).hexdigest()[:8]
            resolved_service_id = f"QCG-SUTRA-{fp}"

        raw_token = execution_token if execution_token is not None else (getattr(config, "INSIGHT_EXECUTION_TOKEN", "") or None)
        resolved_token = raw_token.strip() if isinstance(raw_token, str) and raw_token.strip() else None
        self.service_id = resolved_service_id
        self.authenticator = SDKAuthenticator(
            service_id=resolved_service_id,
            execution_token=resolved_token,
        )
        self.authenticator._keypair = KeyPairResult(
            public_key=pub_bytes,
            private_key_handle=signer._private_key,
            algorithm="ECDSA-P256",
            trust_level=TRUST_CLASSICAL,
        )
        self.audit_log: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._cooldown_until: float = 0.0
        self._cooldown_detail: Optional[Dict[str, Any]] = None

    def _request(
        self,
        method: str,
        endpoint: str,
        body: Optional[Dict[str, Any]] = None,
        authenticated: bool = True,
    ) -> Dict[str, Any]:
        """Execute HTTP call against ICR PQC service with fail-closed error handling."""
        if not getattr(config, "ICR_PQC_ENABLED", True):
            raise ICRPQCError(
                503,
                {
                    "error_code": "PQC_PROVIDER_DISABLED",
                    "message": "ICR PQC integration is disabled via QCG_ICR_PQC_ENABLED=false",
                    "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
                },
            )

        now_mono = time.monotonic()
        with self._lock:
            if self._cooldown_until > now_mono:
                remaining = round(self._cooldown_until - now_mono, 2)
                base_detail = dict(self._cooldown_detail or {})
            else:
                remaining = 0.0
                base_detail = {}
        if remaining > 0.0:
            detail = {
                "error_code": base_detail.get("error_code", "PQC_UPSTREAM_COOLDOWN"),
                "message": f"ICR PQC upstream in cooldown ({remaining}s remaining) after edge/rate-limit response.",
                "retry_after": remaining,
                "upstream_error_code": base_detail.get("error_code"),
                "cf_ray": base_detail.get("cf_ray"),
                "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            }
            self._record_audit(method, endpoint, 503, 0.0, error=detail["message"])
            raise ICRPQCError(503, detail)

        url = f"{self.base_url}{endpoint}"
        headers: Dict[str, str] = {"User-Agent": "BHIV-QCG-Studio/2.0.0"}
        data_bytes: Optional[bytes] = None

        if body is not None:
            data_bytes = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        if authenticated:
            auth_payload = body if body is not None else {}
            headers.update(self.authenticator.build_auth_headers(auth_payload))

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        start = time.monotonic()
        exec_token = getattr(self.authenticator, "_execution_token", None)

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                latency_ms = round((time.monotonic() - start) * 1000, 2)
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
                with self._lock:
                    self._cooldown_until = 0.0
                    self._cooldown_detail = None
                self._record_audit(method, endpoint, resp.getcode(), latency_ms)
                return parsed
        except urllib.error.HTTPError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            raw = exc.read().decode("utf-8", errors="replace")
            resp_headers = exc.headers if exc.headers is not None else {}
            cf_mitigated = resp_headers.get("Cf-Mitigated")
            cf_ray = resp_headers.get("CF-Ray")
            retry_after = _parse_retry_after(resp_headers.get("Retry-After"))
            raw_lower = raw.lower()
            is_cf_challenge = exc.code in (403, 429) and (
                (cf_mitigated and "challenge" in cf_mitigated.lower())
                or "just a moment" in raw_lower
                or "challenges.cloudflare.com" in raw_lower
            )

            if is_cf_challenge:
                cooldown = retry_after if retry_after is not None else 60.0
                detail = {
                    "error_code": "PQC_UPSTREAM_CHALLENGE",
                    "message": "Upstream ICR edge returned a Cloudflare challenge; machine-to-machine request blocked.",
                    "content_type": resp_headers.get("Content-Type"),
                    "cf_ray": cf_ray,
                    "cf_mitigated": cf_mitigated or "challenge",
                    "retry_after": cooldown,
                    "server": resp_headers.get("Server"),
                    "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
                }
                with self._lock:
                    self._cooldown_until = time.monotonic() + cooldown
                    self._cooldown_detail = detail
            else:
                try:
                    err_body = json.loads(raw)
                    detail = err_body.get("detail", err_body) if isinstance(err_body, dict) else err_body
                    if isinstance(detail, str):
                        detail = {"error_code": f"HTTP_{exc.code}", "message": detail}
                except json.JSONDecodeError:
                    detail = {
                        "error_code": "PQC_RATE_LIMITED" if exc.code == 429 else f"HTTP_{exc.code}",
                        "message": raw.strip() or f"{exc.reason or 'Bad Request'} (empty response body)",
                        "content_type": resp_headers.get("Content-Type"),
                        "cf_ray": cf_ray,
                        "server": resp_headers.get("Server"),
                    }
                if isinstance(detail, dict):
                    if retry_after is not None:
                        detail.setdefault("retry_after", retry_after)
                    if exc.code == 429:
                        detail.setdefault("error_code", "PQC_RATE_LIMITED")
                        cooldown = retry_after if retry_after is not None else 30.0
                        self._cooldown_until = time.monotonic() + cooldown
                        self._cooldown_detail = detail
                    if isinstance(detail.get("message"), str):
                        detail["message"] = _redact_secrets(detail["message"], exec_token)
            self._record_audit(method, endpoint, exc.code, latency_ms, error=_redact_secrets(str(detail), exec_token))
            raise ICRPQCError(exc.code, detail)
        except urllib.error.URLError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            detail = {
                "error_code": "PQC_PROVIDER_UNAVAILABLE",
                "message": f"Unable to reach ICR PQC service at {self.base_url}: {exc.reason}",
                "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            }
            self._record_audit(method, endpoint, 503, latency_ms, error=detail["message"])
            raise ICRPQCError(503, detail)
        except TimeoutError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            detail = {
                "error_code": "PQC_PROVIDER_TIMEOUT",
                "message": f"ICR PQC service timed out after {self.timeout}s: {exc}",
                "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            }
            self._record_audit(method, endpoint, 504, latency_ms, error=detail["message"])
            raise ICRPQCError(504, detail)
        except Exception as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            detail = {
                "error_code": "PQC_CLIENT_ERROR",
                "message": f"Unexpected PQC client failure: {exc}",
                "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            }
            self._record_audit(method, endpoint, 502, latency_ms, error=str(exc))
            raise ICRPQCError(502, detail)

    def _record_audit(
        self,
        method: str,
        endpoint: str,
        status_code: int,
        latency_ms: float,
        error: Optional[str] = None,
    ) -> None:
        self.audit_log.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "method": method,
                "endpoint": endpoint,
                "status_code": status_code,
                "latency_ms": latency_ms,
                "error": error,
            }
        )
        if len(self.audit_log) > 200:
            self.audit_log = self.audit_log[-200:]

    # ------------------------------------------------------------------
    # Discovery & Health
    # ------------------------------------------------------------------

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/pqc/health", authenticated=False)

    def capabilities(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/pqc/capabilities", authenticated=False)

    # ------------------------------------------------------------------
    # Key Management & ML-KEM-768
    # ------------------------------------------------------------------

    def generate_key(
        self,
        profile_id: str,
        profile_version: Optional[str] = None,
        minimum_classification: str = "POST_QUANTUM",
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "profile_id": profile_id,
            "profile_version": profile_version,
            "minimum_classification": minimum_classification,
        }
        return self._request("POST", "/api/v1/pqc/keys/generate", body=body, authenticated=True)

    def kem_encapsulate(
        self,
        recipient_key_id: Optional[str] = None,
        recipient_public_key_b64: Optional[str] = None,
        profile_id: str = "PQC-ML-KEM-768",
        profile_version: Optional[str] = None,
        minimum_classification: str = "POST_QUANTUM",
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "recipient_key_id": recipient_key_id,
            "recipient_public_key_b64": recipient_public_key_b64,
            "profile_id": profile_id,
            "profile_version": profile_version,
            "minimum_classification": minimum_classification,
            "trace_id": trace_id,
        }
        return self._request("POST", "/api/v1/pqc/kem/encapsulate", body=body, authenticated=True)

    def kem_decapsulate(
        self,
        key_id: str,
        ciphertext_b64: str,
        profile_id: str = "PQC-ML-KEM-768",
        profile_version: Optional[str] = None,
        minimum_classification: str = "POST_QUANTUM",
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "key_id": key_id,
            "ciphertext_b64": ciphertext_b64,
            "profile_id": profile_id,
            "profile_version": profile_version,
            "minimum_classification": minimum_classification,
            "trace_id": trace_id,
        }
        return self._request("POST", "/api/v1/pqc/kem/decapsulate", body=body, authenticated=True)

    def kem_confirm(
        self,
        session_id: str,
        context: str,
        expected_mac_hex: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "session_id": session_id,
            "context": context,
            "expected_mac_hex": expected_mac_hex,
            "trace_id": trace_id,
        }
        return self._request("POST", "/api/v1/pqc/kem/confirm", body=body, authenticated=True)

    # ------------------------------------------------------------------
    # ML-DSA-65 / Hybrid / Historical ECDSA Sign & Verify
    # ------------------------------------------------------------------

    def sign(
        self,
        key_id: str,
        payload: Any,
        profile_id: Optional[str] = None,
        profile_version: Optional[str] = None,
        minimum_classification: str = "HYBRID",
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "key_id": key_id,
            "payload": payload,
            "profile_id": profile_id,
            "profile_version": profile_version,
            "minimum_classification": minimum_classification,
            "trace_id": trace_id,
        }
        return self._request("POST", "/api/v1/pqc/sign", body=body, authenticated=True)

    def verify(
        self,
        payload: Any,
        signature_b64: str,
        profile_id: str,
        profile_version: Optional[str] = None,
        public_key_b64: Optional[str] = None,
        key_id: Optional[str] = None,
        expected_digest: Optional[str] = None,
        minimum_classification: str = "HYBRID",
        allow_historical_classical_verify: bool = False,
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "payload": payload,
            "signature_b64": signature_b64,
            "profile_id": profile_id,
            "profile_version": profile_version,
            "public_key_b64": public_key_b64,
            "key_id": key_id,
            "expected_digest": expected_digest,
            "minimum_classification": minimum_classification,
            "allow_historical_classical_verify": allow_historical_classical_verify,
            "trace_id": trace_id,
        }
        return self._request("POST", "/api/v1/pqc/verify", body=body, authenticated=True)

    # ------------------------------------------------------------------
    # VAJRA Evidence Envelope Adapter
    # ------------------------------------------------------------------

    def evidence_envelope(
        self,
        key_id: str,
        payload: Any,
        previous_evidence_hash: Optional[str] = None,
        prior_chain_hashes: Optional[List[str]] = None,
        profile_id: Optional[str] = None,
        minimum_classification: str = "HYBRID",
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        genesis_hash = hashlib.sha256(b"GENESIS").hexdigest()
        body: Dict[str, Any] = {
            "key_id": key_id,
            "payload": payload,
            "previous_evidence_hash": previous_evidence_hash or genesis_hash,
            "prior_chain_hashes": prior_chain_hashes,
            "profile_id": profile_id,
            "minimum_classification": minimum_classification,
            "trace_id": trace_id,
        }
        return self._request("POST", "/api/v1/pqc/evidence/envelope", body=body, authenticated=True)

    @staticmethod
    def build_vajra_provenance_request(
        envelope: Dict[str, Any],
        actor_id: str = "QCG-GATEWAY-CORE",
        capability_id: str = "qcg.pqc.software_crypto",
        dataset_id: str = "q-sutra-pqc-evidence",
    ) -> Dict[str, Any]:
        """
        Format a VAJRAPQCEvidenceEnvelope into VAJRA RetrievalProvenanceRequest
        (per ICR integration contract item 7).
        """
        raw_payload = envelope.get("payload")
        canonical_payload = envelope.get("canonical_payload")
        if canonical_payload is None and raw_payload is not None:
            canonical_payload = json.dumps(
                raw_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )

        audit_metadata = {
            "envelope_id": envelope.get("envelope_id"),
            "schema_version": envelope.get("schema_version"),
            "execution_domain": envelope.get("execution_domain", "SOFTWARE_CRYPTOGRAPHY"),
            "algorithm_id": envelope.get("algorithm_id"),
            "profile_id": envelope.get("profile_id"),
            "profile_version": envelope.get("profile_version"),
            "classification": envelope.get("classification"),
            "public_key_id": envelope.get("public_key_id"),
            "public_key_b64": envelope.get("public_key_b64"),
            "signature_type": envelope.get("signature_type"),
            "signature_b64": envelope.get("signature_b64"),
            "signing_timestamp": envelope.get("signing_timestamp"),
            "verification_outcome": envelope.get("verification_outcome"),
            "canonical_digest": envelope.get("canonical_digest"),
            "canonical_payload": canonical_payload,
            "previous_evidence_hash": envelope.get("previous_evidence_hash"),
            "chain_hash": envelope.get("chain_hash"),
            "merkle_root": envelope.get("merkle_root"),
            "migration_metadata": envelope.get("migration_metadata"),
        }
        return {
            "trace_id": envelope.get("trace_id"),
            "actor_id": actor_id,
            "capability_id": capability_id,
            "dataset_id": dataset_id,
            "metadata": audit_metadata,
        }

    # ------------------------------------------------------------------
    # Integrated Q-SUTRA Vertical Slice Orchestration (KEM + DSA + VAJRA)
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_signing_key_id(sign_profile_id: str, explicit_key_id: Optional[str] = None) -> Optional[str]:
        """Resolve configured signing key strictly by profile; never cross-route profiles."""
        if explicit_key_id:
            return explicit_key_id
        if sign_profile_id == "PQC-ML-DSA-65":
            return getattr(config, "ICR_PQC_SIGNING_KEY_ID", "") or None
        if sign_profile_id == "HYBRID-ECDSA-P256-ML-DSA-65":
            return getattr(config, "ICR_PQC_HYBRID_KEY_ID", "") or None
        # Classical/deprecated or unknown profiles must never reuse PQC/Hybrid keys
        return None

    def run_vertical_slice(
        self,
        payload: Any,
        sign_profile_id: str = "PQC-ML-DSA-65",
        minimum_classification: str = "HYBRID",
        previous_evidence_hash: Optional[str] = None,
        prior_chain_hashes: Optional[List[str]] = None,
        trace_id: Optional[str] = None,
        sign_key_id: Optional[str] = None,
        kem_key_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Execute one complete QCG -> PQC (ML-KEM-768 + ML-DSA-65/Hybrid) -> VAJRA
        evidence envelope vertical slice against ICR.
        """
        resolved_trace = trace_id or f"qsutra-{hashlib.sha256(str(time.time()).encode()).hexdigest()[:12]}"

        resolved_sign_key_id = self._resolve_signing_key_id(sign_profile_id, sign_key_id)
        resolved_kem_key_id = kem_key_id or (getattr(config, "ICR_PQC_KEM_KEY_ID", "") or None)

        # 1. ML-KEM-768 Key Establishment & Explicit Key Confirmation
        kem_section: Dict[str, Any]
        kem_confirmed = False
        try:
            if resolved_kem_key_id:
                kem_key = {"key_id": resolved_kem_key_id}
                kem_key_source = "CONFIGURED_PERSISTENT_KEY"
            else:
                kem_key = self.generate_key(
                    profile_id="PQC-ML-KEM-768",
                    minimum_classification="POST_QUANTUM",
                )
                kem_key_source = "GENERATED_SESSION_KEY"
            kem_encap = self.kem_encapsulate(
                recipient_key_id=kem_key["key_id"],
                profile_id="PQC-ML-KEM-768",
                minimum_classification="POST_QUANTUM",
                trace_id=resolved_trace,
            )
            kem_decap = self.kem_decapsulate(
                key_id=kem_key["key_id"],
                ciphertext_b64=kem_encap["ciphertext_b64"],
                profile_id="PQC-ML-KEM-768",
                minimum_classification="POST_QUANTUM",
                trace_id=resolved_trace,
            )
            context_str = f"qsutra-session:{resolved_trace}"
            confirm_init = self.kem_confirm(
                session_id=kem_encap["session_id"],
                context=context_str,
                trace_id=resolved_trace,
            )
            confirm_resp = self.kem_confirm(
                session_id=kem_decap["session_id"],
                context=context_str,
                expected_mac_hex=confirm_init["confirmation_mac_hex"],
                trace_id=resolved_trace,
            )
            kem_confirmed = bool(confirm_resp.get("confirmed"))
            kem_section = {
                "profile_id": "PQC-ML-KEM-768",
                "status": "CONFIRMED" if kem_confirmed else "FAILED",
                "key_source": kem_key_source,
                "key_id": kem_key["key_id"],
                "initiator_session_id": kem_encap["session_id"],
                "responder_session_id": kem_decap["session_id"],
                "decapsulated": kem_decap.get("decapsulated"),
                "key_confirmed": kem_confirmed,
                "confirmation_mac_hex": confirm_resp.get("confirmation_mac_hex"),
            }
        except ICRPQCError as exc:
            err_code = exc.detail.get("error_code") if isinstance(exc.detail, dict) else None
            if (not resolved_kem_key_id) and exc.status_code == 403 and err_code == "KEYSTORE_READ_ONLY":
                kem_section = {
                    "profile_id": "PQC-ML-KEM-768",
                    "status": "SKIPPED_KEYSTORE_READ_ONLY",
                    "key_confirmed": False,
                    "reason": "QCG_ICR_PQC_KEM_KEY_ID is not configured and ICR keystore is read-only",
                }
                kem_confirmed = False
            else:
                raise

        # 2. ML-DSA-65 / Hybrid Signing & Verification
        if resolved_sign_key_id:
            sign_key = {"key_id": resolved_sign_key_id}
        else:
            try:
                sign_key = self.generate_key(
                    profile_id=sign_profile_id,
                    minimum_classification=minimum_classification,
                )
            except ICRPQCError as exc:
                err_code = exc.detail.get("error_code") if isinstance(exc.detail, dict) else None
                if sign_profile_id == "HYBRID-ECDSA-P256-ML-DSA-65" and exc.status_code == 403 and err_code == "KEYSTORE_READ_ONLY":
                    raise ICRPQCError(
                        403,
                        {
                            "error_code": "HYBRID_KEY_NOT_CONFIGURED",
                            "message": (
                                "QCG_ICR_PQC_HYBRID_KEY_ID is not configured and ICR keystore is read-only. "
                                "Provision a dedicated HYBRID-ECDSA-P256-ML-DSA-65 key on ICR and configure QCG_ICR_PQC_HYBRID_KEY_ID."
                            ),
                        },
                    ) from exc
                raise
        sig_res = self.sign(
            key_id=sign_key["key_id"],
            payload=payload,
            profile_id=sign_profile_id,
            minimum_classification=minimum_classification,
            trace_id=resolved_trace,
        )
        verify_res = self.verify(
            payload=payload,
            signature_b64=sig_res["signature_b64"],
            profile_id=sign_profile_id,
            public_key_b64=sig_res["public_key_b64"],
            key_id=sign_key["key_id"],
            expected_digest=sig_res["payload_sha256"],
            minimum_classification=minimum_classification,
            trace_id=resolved_trace,
        )

        # 3. Versioned VAJRA PQC Evidence Envelope linked to QCG Ledger Continuity
        envelope = self.evidence_envelope(
            key_id=sign_key["key_id"],
            payload=payload,
            previous_evidence_hash=previous_evidence_hash,
            prior_chain_hashes=prior_chain_hashes,
            profile_id=sign_profile_id,
            minimum_classification=minimum_classification,
            trace_id=resolved_trace,
        )

        if kem_confirmed and verify_res.get("verified"):
            workflow_status = "COMPLETED"
        elif kem_section.get("status") == "SKIPPED_KEYSTORE_READ_ONLY" and verify_res.get("verified"):
            workflow_status = "PARTIAL"
        else:
            workflow_status = "VERIFICATION_FAILED"

        return {
            "status": workflow_status,
            "trace_id": resolved_trace,
            "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            "quantum_backend_status": "SEPARATE_NOT_INVOKED",
            "qpu_dependency": False,
            "pqc_service_url": self.base_url,
            "kem": kem_section,
            "signature": {
                "profile_id": sign_profile_id,
                "algorithm_id": sig_res.get("algorithm_id"),
                "classification": sig_res.get("classification"),
                "key_id": sign_key["key_id"],
                "payload_sha256": sig_res.get("payload_sha256"),
                "signature_b64": sig_res.get("signature_b64"),
                "public_key_b64": sig_res.get("public_key_b64"),
                "verified": verify_res.get("verified"),
                "reason": verify_res.get("reason"),
            },
            "vajra_envelope": envelope,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
