"""
tests/test_kavach_integration.py — Unit & Route Tests for QCG <-> Cyber-Kavach v1.1

Compliance with Cyber-Kavach Contract Section 7:
  - NEVER sends synthetic events or automated test traffic to the live append-only URL.
  - All HTTP requests are intercepted via mocked urlopen against fake local test URLs.
"""

import io
import json
import urllib.error
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import config
import web_server
from kavach_client import (
    KavachClient,
    KavachClientError,
    build_pqc_envelope_event,
    build_samachar_signal_event,
)


class _FakeHTTPResponse:
    def __init__(self, status: int, body: dict):
        self._status = status
        self._raw = json.dumps(body).encode("utf-8")

    def getcode(self):
        return self._status

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestCanonicalSecurityEventMapping:
    def test_pqc_verified_envelope_maps_to_canonical_v1(self):
        envelope = {
            "envelope_id": "env-test-001",
            "schema_version": "2.1.0-pqc-adapter",
            "trace_id": "qsutra-e2e-trace-123",
            "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            "algorithm_id": "ML-DSA-65",
            "profile_id": "PQC-ML-DSA-65",
            "profile_version": "1.0.0",
            "classification": "POST_QUANTUM",
            "public_key_id": "pk-dsa-01",
            "signature_type": "ML-DSA-65",
            "verification_outcome": "VERIFIED",
            "canonical_digest": "d" * 64,
            "merkle_root": "a" * 64,
            "chain_hash": "b" * 64,
        }
        event = build_pqc_envelope_event(
            envelope=envelope,
            outcome_kind="VERIFIED",
            extra_metadata={"e2e_check": True},
        )

        assert event["schema_version"] == "1.0.0"
        assert event["source_system"] == "qcg"
        assert event["trace_id"] == "qsutra-e2e-trace-123"
        assert event["actor"]["actor_id"] == "svc_qcg"
        assert event["actor"]["actor_type"] == "service"
        assert event["actor"]["role"] == "service_agent"
        assert event["action"] == "verify"
        assert event["resource"]["resource_type"] == "crypto_envelope"
        assert event["resource"]["resource_id"] == "env-test-001"
        assert event["resource"]["integrity_hash"] == "d" * 64
        assert event["outcome"]["status"] == "SUCCESS"
        assert event["outcome"]["reason_code"] == "OPERATION_COMPLETED"
        assert event["metadata"]["crypto_mode"] == "SOFTWARE_CRYPTOGRAPHY"
        assert event["metadata"]["algorithm_id"] == "ML-DSA-65"
        assert event["metadata"]["classification"] == "POST_QUANTUM"
        assert event["metadata"]["merkle_root"] == "a" * 64
        assert event["metadata"]["e2e_check"] is True
        assert "client_ip" in event["metadata"]

    @pytest.mark.parametrize(
        "outcome_kind,expected_action,expected_resource,expected_status,expected_reason",
        [
            ("TAMPER_REJECTED", "verify", "crypto_envelope", "DENIED", "INTEGRITY_HASH_MISMATCH"),
            ("SIGNATURE_INVALID", "verify", "crypto_envelope", "DENIED", "SIGNATURE_INVALID"),
            ("DOWNGRADE_REJECTED", "verify", "pqc_key", "DENIED", "DOWNGRADE_REJECTED"),
            ("KEY_ESTABLISHED", "create", "pqc_key", "SUCCESS", "KEY_ESTABLISHED"),
            ("KEY_ROTATED", "update", "pqc_key", "SUCCESS", "KEY_ROTATED"),
            ("KEY_REVOKED", "revoke", "pqc_key", "SUCCESS", "KEY_REVOKED"),
        ],
    )
    def test_security_event_outcome_matrix(
        self, outcome_kind, expected_action, expected_resource, expected_status, expected_reason
    ):
        ev = build_pqc_envelope_event(
            envelope={"envelope_id": "env-02", "trace_id": "tr-02"},
            outcome_kind=outcome_kind,
        )
        assert ev["action"] == expected_action
        assert ev["resource"]["resource_type"] == expected_resource
        assert ev["outcome"]["status"] == expected_status
        assert ev["outcome"]["reason_code"] == expected_reason

    def test_samachar_signal_mapping(self):
        ev = build_samachar_signal_event(
            samachar_signal_id="sam-sig-42",
            publisher="samachar-intel-feed",
            published_at="2026-12-17T06:00:00Z",
            confidence=0.91,
            context_tags=["pqc-downgrade-watch", "tls-anomaly"],
            trace_id="qsutra-trace-123",
        )
        assert ev["schema_version"] == "1.0.0"
        assert ev["source_system"] == "samachar"
        assert ev["trace_id"] == "qsutra-trace-123"
        assert ev["metadata"]["samachar_signal_id"] == "sam-sig-42"
        assert ev["metadata"]["publisher"] == "samachar-intel-feed"
        assert ev["metadata"]["confidence"] == 0.91
        assert ev["metadata"]["context_tags"] == ["pqc-downgrade-watch", "tls-anomaly"]


class TestKavachClientTransportAndSecurity:
    def test_push_events_sends_x_api_key_and_redacts_audit_log(self):
        secret = "local-unit-test-secret-key"
        client = KavachClient(base_url="http://127.0.0.1:9999", api_key=secret)
        captured = {}

        def _fake_urlopen(req, timeout=15):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResponse(
                200,
                {
                    "events_received": 1,
                    "events_rejected": 0,
                    "events_flagged": 0,
                    "signals": [],
                    "incidents": [],
                    "rejected_events": [],
                    "trace_id": "kavach-tr-1",
                },
            )

        ev = build_pqc_envelope_event(envelope={"envelope_id": "e1", "trace_id": "t1"})
        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = client.push_events([ev])

        assert res["events_received"] == 1
        assert captured["url"] == "http://127.0.0.1:9999/api/v1/events"
        assert captured["headers"]["x-api-key"] == secret
        assert captured["body"]["baseline_events"] == []
        # Secret must be redacted in client audit logs
        assert client.audit_log[-1]["request_headers"]["X-API-Key"] == "***REDACTED***"
        assert secret not in json.dumps(client.audit_log)

    def test_missing_api_key_fails_closed_503(self, monkeypatch):
        monkeypatch.delenv("QCG_KAVACH_API_KEY", raising=False)
        monkeypatch.setattr(config, "KAVACH_API_KEY", "")
        client = KavachClient(base_url="http://127.0.0.1:9999", api_key="")
        with pytest.raises(KavachClientError) as exc_info:
            client.get_incidents()
        assert exc_info.value.status_code == 503
        assert exc_info.value.detail["error_code"] == "KAVACH_API_KEY_MISSING"

    def test_401_unauthorized_propagates(self):
        client = KavachClient(base_url="http://127.0.0.1:9999", api_key="bad-key")
        err_body = json.dumps({"detail": "Invalid API key"}).encode("utf-8")
        http_err = urllib.error.HTTPError(
            url="http://127.0.0.1:9999/api/v1/incidents",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(err_body),
        )
        with patch("urllib.request.urlopen", side_effect=http_err):
            with pytest.raises(KavachClientError) as exc_info:
                client.get_incidents()
        assert exc_info.value.status_code == 401


class TestQCGKavachWebRoutes:
    def test_kavach_routes_registered_on_web_server(self):
        paths = {getattr(r, "path", "") for r in web_server.app.routes}
        expected = {
            "/kavach/health",
            "/qcg/kavach/health",
            "/kavach/posture",
            "/kavach/incidents",
            "/kavach/incidents/{incident_id}",
            "/kavach/incidents/{incident_id}/responses",
            "/kavach/evidence/verify",
            "/kavach/evidence/export",
            "/kavach/events/preview",
            "/kavach/events/push",
            "/kavach/samachar/forward",
        }
        assert expected.issubset(paths)

    def test_kavach_health_and_preview_never_expose_api_key(self, monkeypatch):
        fake_secret = "super-secret-kavach-key-never-leak"

        class _MockKavachClient:
            base_url = "http://127.0.0.1:9999"

            def is_configured(self):
                return True

            def health(self):
                return {"status": "ok", "service": "cyber_runtime"}

            def ready(self):
                return {"ready": True, "response_ready": False}

            def push_events(self, events, baseline_events=None):
                return {"events_received": len(events), "events_rejected": 0, "incidents": []}

        monkeypatch.setattr(web_server, "_get_kavach_client", lambda: _MockKavachClient())
        client = TestClient(web_server.app)

        r_health = client.get("/kavach/health")
        assert r_health.status_code == 200
        body = r_health.json()
        assert body["key_configured"] is True
        assert fake_secret not in json.dumps(body)

        r_prev = client.post(
            "/kavach/events/preview",
            json={
                "envelope": {"envelope_id": "env-prev-1", "trace_id": "tr-prev-1", "merkle_root": "c" * 64},
                "outcome_kind": "DOWNGRADE_REJECTED",
            },
        )
        assert r_prev.status_code == 200
        prev_ev = r_prev.json()["events"][0]
        assert prev_ev["outcome"]["reason_code"] == "DOWNGRADE_REJECTED"
        assert prev_ev["resource"]["resource_type"] == "pqc_key"

        r_push = client.post(
            "/kavach/events/push",
            json={"envelope": {"envelope_id": "env-push-1", "trace_id": "tr-push-1"}, "outcome_kind": "VERIFIED"},
        )
        assert r_push.status_code == 200
        assert r_push.json()["status"] == "PUSHED"
        assert r_push.json()["kavach_response"]["events_received"] == 1

    def test_client_ip_prefers_x_forwarded_for_and_server_ip_over_loopback(self, monkeypatch):
        from kavach_client import resolve_client_ip

        monkeypatch.setenv("QCG_SERVER_IP", "163.128.209.18")
        client = TestClient(web_server.app)

        # 1. Reverse-proxy X-Forwarded-For takes precedence
        r_xff = client.post(
            "/kavach/events/preview",
            headers={"X-Forwarded-For": "203.0.113.42, 10.0.0.5"},
            json={"envelope": {"envelope_id": "env-ip-1", "trace_id": "tr-ip-1"}},
        )
        assert r_xff.status_code == 200
        assert r_xff.json()["events"][0]["metadata"]["client_ip"] == "203.0.113.42"

        # 2. Loopback/testclient falls back to configured QCG_SERVER_IP (never 127.0.0.1)
        r_srv = client.post(
            "/kavach/events/preview",
            json={"envelope": {"envelope_id": "env-ip-2", "trace_id": "tr-ip-2"}},
        )
        assert r_srv.status_code == 200
        assert r_srv.json()["events"][0]["metadata"]["client_ip"] == "163.128.209.18"
        assert resolve_client_ip(explicit_ip="127.0.0.1") == "163.128.209.18"

        # 3. Full URL pasted into QCG_SERVER_IP normalizes cleanly to bare IP
        monkeypatch.setenv("QCG_SERVER_IP", "http://163.128.209.18:8091")
        assert resolve_client_ip() == "163.128.209.18"
