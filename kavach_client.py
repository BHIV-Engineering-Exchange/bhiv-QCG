"""
kavach_client.py — Server-Side Client & Canonical Event Mapper for Cyber-Kavach (Q-SUTRA)

Connects QCG (Quantum Communication Gateway) to Cyber-Kavach v1.1:
  - GET  /health, /ready                     (unauthenticated liveness & readiness)
  - POST /api/v1/events                      (Canonical Security Event v1.0.0 batch push)
  - GET  /api/v1/incidents                   (correlated incidents)
  - GET  /api/v1/incidents/{id}              (full incident details)
  - GET  /api/v1/incidents/{id}/responses    (proposed actions & human review outcome)
  - GET  /api/v1/evidence/verify             (hash-chain integrity verification)
  - GET  /api/v1/evidence/export             (JSON evidence + incidents export)
  - GET  /api/v1/kavach/posture              (overall security posture summary)
  - GET  /api/v1/exposure/assets             (lab exposure assets)
  - GET  /api/v1/exposure/findings           (lab exposure findings)

Security & Governance Invariants:
  - X-API-Key stays strictly server-side (never exposed to browser or logs).
  - Live evidence log is append-only: automated tests MUST target a local or mocked runtime.
  - Human authority preserved: Cyber-Kavach responses remain human-governed.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import config

logger = logging.getLogger("qcg.kavach_client")

ALLOWED_ACTIONS = frozenset({
    "anchor", "create", "delete", "download", "escalate", "execute",
    "freeze", "login", "logout", "read", "revoke", "unfreeze", "update",
    "upload", "verify",
})

ALLOWED_OUTCOME_STATUSES = frozenset({"SUCCESS", "DENIED", "ERROR", "WARNING"})

ALLOWED_RESOURCE_TYPES = frozenset({
    "crypto_envelope", "pqc_key", "artifact", "case", "evidence",
    "policy", "system_config", "transaction", "user", "wallet",
})


class KavachClientError(Exception):
    """Fail-closed exception carrying HTTP status and structured detail."""

    def __init__(self, status_code: int, detail: Any):
        self.status_code = status_code
        self.detail = detail
        msg = detail.get("message") if isinstance(detail, dict) else str(detail)
        super().__init__(f"Cyber-Kavach Error ({status_code}): {msg}")


def _redact_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """Strip sensitive authentication headers before recording logs."""
    redacted: Dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in ("x-api-key", "x-reviewer-key", "x-seva-key", "authorization"):
            redacted[k] = "***REDACTED***"
        else:
            redacted[k] = v
    return redacted


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_LOOPBACK_IPS = frozenset({"", "127.0.0.1", "::1", "localhost", "testclient"})


def _is_non_loopback_ip(ip: Optional[str]) -> bool:
    return bool(ip and ip.strip() not in _LOOPBACK_IPS)


def _detect_outbound_ip() -> str:
    """Detect non-loopback host/outbound interface IP without transmitting packets."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("1.1.1.1", 80))
            ip = sock.getsockname()[0]
            if _is_non_loopback_ip(ip):
                return ip
        finally:
            sock.close()
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if _is_non_loopback_ip(ip):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def _normalize_ip_or_host(value: Optional[str]) -> str:
    """Extract bare IP/host if someone sets a URL like http://163.128.209.18:8091."""
    if not value:
        return ""
    raw = value.strip()
    if "://" in raw:
        parsed = urllib.parse.urlparse(raw)
        return (parsed.hostname or "").strip()
    if raw.count(":") == 1 and "." in raw:
        # IPv4:port
        return raw.split(":", 1)[0].strip()
    return raw


def resolve_client_ip(request: Any = None, explicit_ip: Optional[str] = None) -> str:
    """
    Resolve the real originating client IP or QCG server IP instead of 127.0.0.1.

    Order:
      1. Explicit non-loopback client_ip
      2. Reverse-proxy X-Forwarded-For (leftmost non-loopback entry)
      3. Reverse-proxy X-Real-IP
      4. Direct socket request.client.host (if non-loopback)
      5. Configured QCG_SERVER_IP (e.g., production VM IP; strips scheme/port if URL given)
      6. Detected non-loopback outbound host IP
    """
    norm_explicit = _normalize_ip_or_host(explicit_ip)
    if _is_non_loopback_ip(norm_explicit):
        return norm_explicit

    if request is not None:
        headers = getattr(request, "headers", None)
        if headers:
            xff = headers.get("x-forwarded-for") or headers.get("X-Forwarded-For")
            if xff:
                for part in xff.split(","):
                    candidate = _normalize_ip_or_host(part)
                    if _is_non_loopback_ip(candidate):
                        return candidate
            x_real = _normalize_ip_or_host(headers.get("x-real-ip") or headers.get("X-Real-IP"))
            if _is_non_loopback_ip(x_real):
                return x_real
        client_obj = getattr(request, "client", None)
        host = _normalize_ip_or_host(getattr(client_obj, "host", None) if client_obj else None)
        if _is_non_loopback_ip(host):
            return host

    configured_ip = _normalize_ip_or_host(os.environ.get("QCG_SERVER_IP") or getattr(config, "SERVER_IP", ""))
    if _is_non_loopback_ip(configured_ip):
        return configured_ip

    return _detect_outbound_ip()


def build_canonical_security_event(
    *,
    event_type: str,
    action: str,
    resource_type: str,
    resource_id: str,
    outcome_status: str,
    reason_code: str,
    message: str,
    trace_id: str,
    source_system: str = "qcg",
    integrity_hash: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    client_ip: Optional[str] = None,
    actor_id: str = "svc_qcg",
    actor_type: str = "service",
    role: str = "service_agent",
    event_id: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build a Cyber-Kavach Canonical Security Event v1.0.0 dictionary.
    """
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Unsupported action '{action}'. Must be one of {sorted(ALLOWED_ACTIONS)}")
    if outcome_status not in ALLOWED_OUTCOME_STATUSES:
        raise ValueError(
            f"Unsupported outcome status '{outcome_status}'. Must be one of {sorted(ALLOWED_OUTCOME_STATUSES)}"
        )
    if resource_type not in ALLOWED_RESOURCE_TYPES:
        raise ValueError(
            f"Unsupported resource_type '{resource_type}'. Must be one of {sorted(ALLOWED_RESOURCE_TYPES)}"
        )

    resource: Dict[str, Any] = {
        "resource_type": resource_type,
        "resource_id": resource_id,
    }
    if integrity_hash:
        resource["integrity_hash"] = integrity_hash

    event_meta: Dict[str, Any] = dict(metadata or {})
    if _is_non_loopback_ip(client_ip):
        event_meta["client_ip"] = client_ip.strip()
    elif not _is_non_loopback_ip(event_meta.get("client_ip")):
        event_meta["client_ip"] = resolve_client_ip()

    return {
        "schema_version": "1.0.0",
        "event_id": event_id or str(uuid.uuid4()),
        "event_type": event_type,
        "timestamp": timestamp or _utc_now_iso(),
        "source_system": source_system,
        "trace_id": trace_id,
        "actor": {
            "actor_id": actor_id,
            "actor_type": actor_type,
            "role": role,
            "authenticated": True,
            "auth_method": "api_key",
        },
        "action": action,
        "resource": resource,
        "outcome": {
            "status": outcome_status,
            "reason_code": reason_code,
            "message": message,
        },
        "metadata": event_meta,
    }


def build_pqc_envelope_event(
    *,
    envelope: Optional[Dict[str, Any]] = None,
    signature_info: Optional[Dict[str, Any]] = None,
    outcome_kind: str = "VERIFIED",
    trace_id: Optional[str] = None,
    reason_message: Optional[str] = None,
    client_ip: Optional[str] = None,
    extra_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Map a VAJRA PQC evidence envelope or PQC verification/downgrade event into
    Canonical Security Event v1.0.0 per Cyber-Kavach spec Section 3.1.

    Supported outcome_kind values:
      - VERIFIED            -> action=verify, status=SUCCESS, reason_code=OPERATION_COMPLETED
      - TAMPER_REJECTED     -> action=verify, status=DENIED,  reason_code=INTEGRITY_HASH_MISMATCH
      - SIGNATURE_INVALID   -> action=verify, status=DENIED,  reason_code=SIGNATURE_INVALID
      - DOWNGRADE_REJECTED  -> action=verify, status=DENIED,  reason_code=DOWNGRADE_REJECTED
      - KEY_ESTABLISHED     -> action=create, status=SUCCESS, reason_code=KEY_ESTABLISHED
      - KEY_ROTATED         -> action=update, status=SUCCESS, reason_code=KEY_ROTATED
      - KEY_REVOKED         -> action=revoke, status=SUCCESS, reason_code=KEY_REVOKED
    """
    env = envelope or {}
    sig = signature_info or {}

    resolved_trace = trace_id or env.get("trace_id") or f"qsutra-{uuid.uuid4().hex[:12]}"
    envelope_id = env.get("envelope_id") or sig.get("key_id") or f"env-{resolved_trace}"
    integrity_hash = (
        env.get("canonical_digest")
        or sig.get("payload_sha256")
        or env.get("chain_hash")
    )

    mapping = {
        "VERIFIED": ("pqc.verify", "verify", "crypto_envelope", "SUCCESS", "OPERATION_COMPLETED", "PQC verification passed"),
        "TAMPER_REJECTED": ("pqc.verify", "verify", "crypto_envelope", "DENIED", "INTEGRITY_HASH_MISMATCH", "Tampered payload rejected"),
        "SIGNATURE_INVALID": ("pqc.verify", "verify", "crypto_envelope", "DENIED", "SIGNATURE_INVALID", "Invalid PQC signature rejected"),
        "DOWNGRADE_REJECTED": ("pqc.policy", "verify", "pqc_key", "DENIED", "DOWNGRADE_REJECTED", "Policy disallowed classical downgrade"),
        "KEY_ESTABLISHED": ("pqc.key_establish", "create", "pqc_key", "SUCCESS", "KEY_ESTABLISHED", "PQC key established"),
        "KEY_ROTATED": ("pqc.key_establish", "update", "pqc_key", "SUCCESS", "KEY_ROTATED", "PQC key rotated"),
        "KEY_REVOKED": ("pqc.key_establish", "revoke", "pqc_key", "SUCCESS", "KEY_REVOKED", "PQC key revoked"),
    }
    if outcome_kind not in mapping:
        raise ValueError(f"Unsupported outcome_kind '{outcome_kind}'. Must be one of {sorted(mapping)}")

    event_type, action, resource_type, status_val, reason_code, default_msg = mapping[outcome_kind]

    resolved_ip = resolve_client_ip(explicit_ip=client_ip)
    metadata: Dict[str, Any] = {
        "client_ip": resolved_ip,
        "crypto_mode": env.get("execution_domain") or "SOFTWARE_CRYPTOGRAPHY",
        "algorithm_id": env.get("algorithm_id") or sig.get("algorithm_id"),
        "profile_id": env.get("profile_id") or sig.get("profile_id"),
        "profile_version": env.get("profile_version") or "1.0.0",
        "classification": env.get("classification") or sig.get("classification"),
        "public_key_id": env.get("public_key_id") or sig.get("key_id"),
        "signature_type": env.get("signature_type") or sig.get("algorithm_id"),
        "verification_outcome": env.get("verification_outcome") or outcome_kind,
        "merkle_root": env.get("merkle_root"),
    }
    if extra_metadata:
        metadata.update(extra_metadata)
    # Remove None entries cleanly while retaining non-null PQC fields
    metadata = {k: v for k, v in metadata.items() if v is not None}

    return build_canonical_security_event(
        event_type=event_type,
        action=action,
        resource_type=resource_type,
        resource_id=str(envelope_id),
        outcome_status=status_val,
        reason_code=reason_code,
        message=reason_message or default_msg,
        trace_id=resolved_trace,
        source_system="qcg",
        integrity_hash=integrity_hash,
        metadata=metadata,
        client_ip=client_ip,
    )


def build_samachar_signal_event(
    *,
    samachar_signal_id: str,
    publisher: str,
    published_at: str,
    confidence: float,
    context_tags: Optional[List[str]] = None,
    summary: str = "Samachar threat/context signal ingested",
    trace_id: Optional[str] = None,
    severity_status: str = "WARNING",
    client_ip: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build a Canonical Security Event v1.0.0 for a Samachar threat/context signal
    per Cyber-Kavach spec Section 4 (source_system="samachar").
    """
    resolved_trace = trace_id or f"samachar-{uuid.uuid4().hex[:12]}"
    resolved_ip = resolve_client_ip(explicit_ip=client_ip)
    return build_canonical_security_event(
        event_type="samachar.signal",
        action="upload",
        resource_type="evidence",
        resource_id=samachar_signal_id,
        outcome_status=severity_status,
        reason_code="SAMACHAR_SIGNAL_INGESTED",
        message=summary,
        trace_id=resolved_trace,
        source_system="samachar",
        actor_id="svc_samachar",
        actor_type="service",
        role="service_agent",
        client_ip=resolved_ip,
        metadata={
            "client_ip": resolved_ip,
            "samachar_signal_id": samachar_signal_id,
            "publisher": publisher,
            "published_at": published_at,
            "confidence": confidence,
            "context_tags": list(context_tags or []),
            "trace_id": resolved_trace,
        },
    )


class KavachClient:
    """Server-side HTTP client for Cyber-Kavach v1.1 APIs."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: Optional[int] = None,
    ):
        resolved_url = base_url or getattr(config, "KAVACH_API_URL", "https://kavach.blackholeinfiverse.com")
        self.base_url = resolved_url.rstrip("/")
        self._api_key = (
            api_key
            if api_key is not None
            else (os.environ.get("QCG_KAVACH_API_KEY") or getattr(config, "KAVACH_API_KEY", ""))
        )
        self.timeout = timeout if timeout is not None else getattr(config, "KAVACH_TIMEOUT_SECONDS", 15)
        self.audit_log: List[Dict[str, Any]] = []

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def _request(
        self,
        method: str,
        endpoint: str,
        body: Optional[Dict[str, Any]] = None,
        authenticated: bool = True,
    ) -> Dict[str, Any]:
        if not getattr(config, "KAVACH_ENABLED", True):
            raise KavachClientError(
                503,
                {
                    "error_code": "KAVACH_DISABLED",
                    "message": "Cyber-Kavach integration is disabled via QCG_KAVACH_ENABLED=false",
                },
            )

        url = f"{self.base_url}{endpoint}"
        headers: Dict[str, str] = {"User-Agent": "BHIV-QCG-KavachBridge/1.0.0"}

        if authenticated:
            key = self._api_key or os.environ.get("QCG_KAVACH_API_KEY", "")
            if not key:
                raise KavachClientError(
                    503,
                    {
                        "error_code": "KAVACH_API_KEY_MISSING",
                        "message": "QCG_KAVACH_API_KEY is not configured in server environment",
                    },
                )
            headers["X-API-Key"] = key

        data_bytes: Optional[bytes] = None
        if body is not None:
            data_bytes = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
        start = time.monotonic()

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                latency_ms = round((time.monotonic() - start) * 1000, 2)
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
                self._record_audit(method, endpoint, resp.getcode(), latency_ms, headers)
                return parsed
        except urllib.error.HTTPError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                err_body = json.loads(raw)
                detail = err_body.get("detail", err_body) if isinstance(err_body, dict) else err_body
            except json.JSONDecodeError:
                detail = {"error_code": f"HTTP_{exc.code}", "message": raw or str(exc)}
            self._record_audit(method, endpoint, exc.code, latency_ms, headers, error=str(detail))
            raise KavachClientError(exc.code, detail)
        except urllib.error.URLError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            detail = {
                "error_code": "KAVACH_UNAVAILABLE",
                "message": f"Unable to reach Cyber-Kavach at {self.base_url}: {exc.reason}",
            }
            self._record_audit(method, endpoint, 503, latency_ms, headers, error=detail["message"])
            raise KavachClientError(503, detail)
        except TimeoutError as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            detail = {
                "error_code": "KAVACH_TIMEOUT",
                "message": f"Cyber-Kavach timed out after {self.timeout}s: {exc}",
            }
            self._record_audit(method, endpoint, 504, latency_ms, headers, error=detail["message"])
            raise KavachClientError(504, detail)
        except Exception as exc:
            latency_ms = round((time.monotonic() - start) * 1000, 2)
            detail = {
                "error_code": "KAVACH_CLIENT_ERROR",
                "message": f"Unexpected Cyber-Kavach client error: {exc}",
            }
            self._record_audit(method, endpoint, 502, latency_ms, headers, error=str(exc))
            raise KavachClientError(502, detail)

    def _record_audit(
        self,
        method: str,
        endpoint: str,
        status_code: int,
        latency_ms: float,
        headers: Dict[str, str],
        error: Optional[str] = None,
    ) -> None:
        self.audit_log.append({
            "timestamp": _utc_now_iso(),
            "method": method,
            "endpoint": endpoint,
            "status_code": status_code,
            "latency_ms": latency_ms,
            "request_headers": _redact_headers(headers),
            "error": error,
        })
        if len(self.audit_log) > 200:
            self.audit_log = self.audit_log[-200:]

    # -- Unauthenticated Liveness / Readiness ------------------------------

    def health(self) -> Dict[str, Any]:
        return self._request("GET", "/health", authenticated=False)

    def ready(self) -> Dict[str, Any]:
        return self._request("GET", "/ready", authenticated=False)

    # -- Event Ingestion (Section 3) ---------------------------------------

    def push_events(
        self,
        events: List[Dict[str, Any]],
        baseline_events: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not events:
            raise KavachClientError(400, {"error_code": "EMPTY_EVENTS", "message": "events list must not be empty"})
        body = {
            "events": events,
            "baseline_events": baseline_events if baseline_events is not None else [],
        }
        return self._request("POST", "/api/v1/events", body=body, authenticated=True)

    # -- Posture, Query & Export (Section 5) -------------------------------

    def get_incidents(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/incidents", authenticated=True)

    def get_incident(self, incident_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/v1/incidents/{incident_id}", authenticated=True)

    def get_incident_responses(self, incident_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/api/v1/incidents/{incident_id}/responses", authenticated=True)

    def verify_evidence(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/evidence/verify", authenticated=True)

    def export_evidence(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/evidence/export", authenticated=True)

    def get_posture(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/kavach/posture", authenticated=True)

    def get_exposure_assets(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/exposure/assets", authenticated=True)

    def get_exposure_findings(self) -> Dict[str, Any]:
        return self._request("GET", "/api/v1/exposure/findings", authenticated=True)
