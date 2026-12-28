"""
tests/test_qcg_pqc_integration.py — QCG <-> ICR PQC Integration Tests

Verifies QCG's integration with Insight-Constitutional-Runtime (ICR) PQC APIs
across acceptance criteria A01, A02, A03, A04, A05, A06, A08, and A09 without
requiring live network access (deterministic mocked HTTP transport) plus FastAPI
TestClient route checks.
"""

import io
import json
import urllib.error
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import config
import web_server
from pqc_client import ICRPQCClient, ICRPQCError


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


class TestICRPQCClientUnit:
    def test_auth_headers_include_mode_b_and_optional_bearer(self, monkeypatch):
        monkeypatch.setattr(config, "INSIGHT_EXECUTION_TOKEN", "test-icr-bearer-token")
        client = ICRPQCClient(base_url="http://localhost:8000", service_id="QCG-GATEWAY-CORE")

        captured = {}

        def _fake_urlopen(req, timeout=25):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            return _FakeHTTPResponse(
                200,
                {
                    "key_id": "pk-test-01",
                    "owner_service_id": "QCG-GATEWAY-CORE",
                    "profile_id": "PQC-ML-DSA-65",
                    "profile_version": "1.0.0",
                    "algorithm_id": "ML-DSA-65",
                    "classification": "POST_QUANTUM",
                    "public_key_b64": "AAAA",
                    "status": "ACTIVE",
                    "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
                },
            )

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = client.generate_key("PQC-ML-DSA-65", minimum_classification="POST_QUANTUM")

        assert res["key_id"] == "pk-test-01"
        assert captured["url"] == "http://localhost:8000/api/v1/pqc/keys/generate"
        assert captured["headers"]["authorization"] == "Bearer test-icr-bearer-token"
        assert captured["headers"]["x-service-id"] == "QCG-GATEWAY-CORE"
        assert "x-service-signature" in captured["headers"]
        assert "x-service-publickey" in captured["headers"]

    def test_downgrade_rejection_propagates_403_without_fallback(self):
        client = ICRPQCClient(base_url="http://localhost:8000")
        err_body = json.dumps(
            {
                "detail": {
                    "error_code": "DOWNGRADE_REJECTED",
                    "message": "Classical profile disallowed under POST_QUANTUM policy",
                    "requested_profile": "CLASSICAL-ECDSA-P256",
                    "policy_minimum": "POST_QUANTUM",
                }
            }
        ).encode("utf-8")
        http_err = urllib.error.HTTPError(
            url="http://localhost:8000/api/v1/pqc/keys/generate",
            code=403,
            msg="Forbidden",
            hdrs=None,
            fp=io.BytesIO(err_body),
        )
        with patch("urllib.request.urlopen", side_effect=http_err):
            with pytest.raises(ICRPQCError) as exc_info:
                client.generate_key("CLASSICAL-ECDSA-P256", minimum_classification="POST_QUANTUM")

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "DOWNGRADE_REJECTED"

    def test_provider_unavailable_fails_closed_with_503(self):
        client = ICRPQCClient(base_url="http://127.0.0.1:59999")
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused")):
            with pytest.raises(ICRPQCError) as exc_info:
                client.health()

        assert exc_info.value.status_code == 503
        assert exc_info.value.detail["error_code"] == "PQC_PROVIDER_UNAVAILABLE"
        assert exc_info.value.detail["execution_domain"] == "SOFTWARE_CRYPTOGRAPHY"

    def test_vajra_provenance_mapping_fields(self):
        envelope = {
            "envelope_id": "env-001",
            "schema_version": "2.1.0-pqc-adapter",
            "trace_id": "qsutra-abc123",
            "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            "algorithm_id": "ML-DSA-65",
            "profile_id": "PQC-ML-DSA-65",
            "profile_version": "1.0.0",
            "classification": "POST_QUANTUM",
            "public_key_id": "pk-dsa-01",
            "signature_type": "ML-DSA-65",
            "signing_timestamp": "2026-12-05T10:00:00+00:00",
            "verification_outcome": "SIGNED",
            "canonical_digest": "a" * 64,
            "previous_evidence_hash": "b" * 64,
            "chain_hash": "c" * 64,
            "merkle_root": "d" * 64,
            "migration_metadata": {"legacy_ecdsa_supported": True},
        }
        req = ICRPQCClient.build_vajra_provenance_request(envelope)
        assert req["trace_id"] == "qsutra-abc123"
        assert req["actor_id"] == "QCG-GATEWAY-CORE"
        assert req["capability_id"] == "qcg.pqc.software_crypto"
        assert req["dataset_id"] == "q-sutra-pqc-evidence"
        assert req["metadata"]["algorithm_id"] == "ML-DSA-65"
        assert req["metadata"]["merkle_root"] == "d" * 64


class TestQCGPQCWebEndpoints:
    def test_pqc_routes_registered_on_web_server(self):
        paths = {getattr(r, "path", "") for r in web_server.app.routes}
        expected = {
            "/pqc/health",
            "/qcg/pqc/health",
            "/pqc/capabilities",
            "/pqc/keys/generate",
            "/pqc/kem/encapsulate",
            "/pqc/kem/decapsulate",
            "/pqc/kem/confirm",
            "/pqc/sign",
            "/pqc/verify",
            "/pqc/evidence/envelope",
            "/pqc/workflow/demo",
        }
        assert expected.issubset(paths)

    def test_pqc_workflow_demo_endpoint_separates_qpu_and_no_private_secrets(self, monkeypatch):
        class _MockPQCClient:
            def run_vertical_slice(self, **kwargs):
                return {
                    "status": "COMPLETED",
                    "trace_id": "qsutra-mock-01",
                    "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
                    "quantum_backend_status": "SEPARATE_NOT_INVOKED",
                    "qpu_dependency": False,
                    "kem": {
                        "profile_id": "PQC-ML-KEM-768",
                        "key_id": "pk-kem-1",
                        "decapsulated": True,
                        "key_confirmed": True,
                        "confirmation_mac_hex": "deadbeef" * 8,
                    },
                    "signature": {
                        "profile_id": "PQC-ML-DSA-65",
                        "algorithm_id": "ML-DSA-65",
                        "classification": "POST_QUANTUM",
                        "key_id": "pk-dsa-1",
                        "verified": True,
                        "reason": "Signature valid",
                    },
                    "vajra_envelope": {
                        "envelope_id": "env-mock-1",
                        "schema_version": "2.1.0-pqc-adapter",
                        "trace_id": "qsutra-mock-01",
                        "algorithm_id": "ML-DSA-65",
                        "profile_id": "PQC-ML-DSA-65",
                        "profile_version": "1.0.0",
                        "merkle_root": "f" * 64,
                    },
                }

        monkeypatch.setattr(web_server, "_get_pqc_client", lambda: _MockPQCClient())
        client = TestClient(web_server.app)

        resp = client.post("/pqc/workflow/demo", json={"payload": {"msg": "hello-qsutra"}})
        assert resp.status_code == 200
        body = resp.json()

        assert body["status"] == "COMPLETED"
        assert body["execution_domain"] == "SOFTWARE_CRYPTOGRAPHY"
        assert body["quantum_backend_status"] == "SEPARATE_NOT_INVOKED"
        assert body["qpu_dependency"] is False
        assert body["kem"]["key_confirmed"] is True
        assert body["signature"]["verified"] is True
        # Ensure zero private keys or raw shared secrets leak in JSON
        serialized = json.dumps(body).lower()
        assert "private_key" not in serialized
        assert "secret_bytes" not in serialized
        assert "shared_secret" not in serialized

    def test_pqc_downgrade_endpoint_surfaces_403(self, monkeypatch):
        class _RejectingClient:
            def generate_key(self, **kwargs):
                raise ICRPQCError(
                    403,
                    {
                        "error_code": "DOWNGRADE_REJECTED",
                        "message": "Classical profile rejected",
                    },
                )

        monkeypatch.setattr(web_server, "_get_pqc_client", lambda: _RejectingClient())
        client = TestClient(web_server.app)
        resp = client.post(
            "/pqc/keys/generate",
            json={"profile_id": "CLASSICAL-ECDSA-P256", "minimum_classification": "POST_QUANTUM"},
        )
        assert resp.status_code == 403
        assert resp.json()["detail"]["error_code"] == "DOWNGRADE_REJECTED"

    def test_run_vertical_slice_reuses_configured_signing_key_id(self, monkeypatch):
        from pqc_client import ICRPQCClient
        import config as qcg_config

        monkeypatch.setattr(qcg_config, "ICR_PQC_SIGNING_KEY_ID", "pk-6b10d37d3f809c45")
        client = ICRPQCClient(base_url="https://icr.example.test")
        calls = []

        def fake_gen_key(**kwargs):
            calls.append(("generate_key", kwargs["profile_id"]))
            if kwargs["profile_id"] == "PQC-ML-KEM-768":
                return {"key_id": "pk-kem-ephem"}
            raise AssertionError("generate_key must not be called for signing when ICR_PQC_SIGNING_KEY_ID is set")

        monkeypatch.setattr(client, "generate_key", fake_gen_key)
        monkeypatch.setattr(client, "kem_encapsulate", lambda **k: {"session_id": "s1", "ciphertext_b64": "Y3Q="})
        monkeypatch.setattr(client, "kem_decapsulate", lambda **k: {"session_id": "s2", "decapsulated": True})
        monkeypatch.setattr(client, "kem_confirm", lambda **k: {"confirmed": True, "confirmation_mac_hex": "00" * 32})
        monkeypatch.setattr(
            client,
            "sign",
            lambda **k: {
                "algorithm_id": "ML-DSA-65",
                "classification": "POST_QUANTUM",
                "payload_sha256": "a" * 64,
                "signature_b64": "c2ln",
                "public_key_b64": "cHVi",
            },
        )
        monkeypatch.setattr(client, "verify", lambda **k: {"verified": True, "reason": "ok"})
        monkeypatch.setattr(client, "evidence_envelope", lambda **k: {"envelope_id": "ev-1", "public_key_id": k["key_id"]})

        out = client.run_vertical_slice(payload={"probe": "reuse-key"})
        assert out["signature"]["key_id"] == "pk-6b10d37d3f809c45"
        assert calls == [("generate_key", "PQC-ML-KEM-768")]

    def test_http_400_empty_body_surfaces_headers_and_reason(self, monkeypatch):
        import io
        import urllib.error
        from email.message import Message
        from pqc_client import ICRPQCClient, ICRPQCError

        hdrs = Message()
        hdrs["Content-Type"] = "text/plain"
        hdrs["CF-Ray"] = "test-ray-400"
        exc = urllib.error.HTTPError(
            url="https://icr.example.test/api/v1/pqc/evidence/envelope",
            code=400,
            msg="Bad Request",
            hdrs=hdrs,
            fp=io.BytesIO(b""),
        )
        monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: (_ for _ in ()).throw(exc))
        client = ICRPQCClient(base_url="https://icr.example.test", execution_token="tok-123\n")
        assert client.authenticator._execution_token == "tok-123"
        try:
            client.evidence_envelope(key_id="pk-6b10d37d3f809c45", payload={"a": 1})
            raise AssertionError("Expected ICRPQCError")
        except ICRPQCError as err:
            assert err.status_code == 400
            assert err.detail["cf_ray"] == "test-ray-400"
            assert "empty response body" in err.detail["message"]

    def test_run_vertical_slice_skips_kem_when_keystore_read_only(self, monkeypatch):
        from pqc_client import ICRPQCClient, ICRPQCError
        import config as qcg_config

        monkeypatch.setattr(qcg_config, "ICR_PQC_SIGNING_KEY_ID", "pk-6b10d37d3f809c45")
        client = ICRPQCClient(base_url="https://icr.example.test")

        def fail_ro(**kwargs):
            raise ICRPQCError(403, {"error_code": "KEYSTORE_READ_ONLY", "message": "read-only"})

        monkeypatch.setattr(client, "generate_key", fail_ro)
        monkeypatch.setattr(
            client,
            "sign",
            lambda **k: {
                "algorithm_id": "ML-DSA-65",
                "classification": "POST_QUANTUM",
                "payload_sha256": "b" * 64,
                "signature_b64": "c2ln",
                "public_key_b64": "cHVi",
            },
        )
        monkeypatch.setattr(client, "verify", lambda **k: {"verified": True, "reason": "ok"})
        monkeypatch.setattr(client, "evidence_envelope", lambda **k: {"envelope_id": "ev-ro-1", "public_key_id": k["key_id"]})

        out = client.run_vertical_slice(payload={"probe": "ro-kem-skip"})
        assert out["status"] == "PARTIAL"
        assert out["kem"]["status"] == "SKIPPED_KEYSTORE_READ_ONLY"
        assert out["kem"]["key_confirmed"] is False
        assert out["signature"]["key_id"] == "pk-6b10d37d3f809c45"

    def test_http_429_cloudflare_challenge_triggers_cooldown_and_hides_html(self, monkeypatch):
        import io
        import urllib.error
        from email.message import Message
        from pqc_client import ICRPQCClient, ICRPQCError

        calls = {"count": 0}

        def fake_urlopen(*args, **kwargs):
            calls["count"] += 1
            hdrs = Message()
            hdrs["Content-Type"] = "text/html; charset=UTF-8"
            hdrs["CF-Ray"] = "cf-ray-429"
            hdrs["Cf-Mitigated"] = "challenge"
            hdrs["Retry-After"] = "45"
            hdrs["Server"] = "cloudflare"
            raise urllib.error.HTTPError(
                url="https://icr.example.test/api/v1/pqc/health",
                code=429,
                msg="Too Many Requests",
                hdrs=hdrs,
                fp=io.BytesIO(b"<!DOCTYPE html><html><title>Just a moment...</title></html>"),
            )

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        client = ICRPQCClient(base_url="https://icr.example.test")

        try:
            client.health()
            raise AssertionError("Expected ICRPQCError")
        except ICRPQCError as err:
            assert err.status_code == 429
            assert err.detail["error_code"] == "PQC_UPSTREAM_CHALLENGE"
            assert err.detail["cf_mitigated"] == "challenge"
            assert err.detail["cf_ray"] == "cf-ray-429"
            assert err.detail["retry_after"] == 45.0
            assert "<html" not in err.detail["message"].lower()

        # Second call during cooldown must fail closed without hitting urlopen again
        try:
            client.health()
            raise AssertionError("Expected cooldown ICRPQCError")
        except ICRPQCError as err2:
            assert err2.status_code == 503
            assert err2.detail["error_code"] == "PQC_UPSTREAM_CHALLENGE"
            assert calls["count"] == 1

    def test_http_429_json_and_secret_redaction_and_recovery(self, monkeypatch):
        import io
        import json
        import urllib.error
        from email.message import Message
        from pqc_client import ICRPQCClient, ICRPQCError

        state = {"mode": "429"}

        class _OkResp:
            def getcode(self):
                return 200

            def read(self):
                return json.dumps({"status": "UP"}).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(*args, **kwargs):
            if state["mode"] == "429":
                hdrs = Message()
                hdrs["Content-Type"] = "application/json"
                hdrs["Retry-After"] = "12"
                raise urllib.error.HTTPError(
                    url="https://icr.example.test/api/v1/pqc/health",
                    code=429,
                    msg="Too Many Requests",
                    hdrs=hdrs,
                    fp=io.BytesIO(b'{"detail":{"error_code":"RATE_LIMIT","message":"Bearer super-secret-tok rejected"}}'),
                )
            if state["mode"] == "timeout":
                raise TimeoutError("timed out")
            return _OkResp()

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        client = ICRPQCClient(base_url="https://icr.example.test", execution_token="super-secret-tok")

        try:
            client.health()
            raise AssertionError("Expected 429")
        except ICRPQCError as err:
            assert err.status_code == 429
            assert err.detail["retry_after"] == 12.0
            assert "super-secret-tok" not in err.detail["message"]

        # Simulate cooldown expiry and timeout -> 504
        client._cooldown_until = 0.0
        state["mode"] = "timeout"
        try:
            client.health()
            raise AssertionError("Expected 504")
        except ICRPQCError as err:
            assert err.status_code == 504
            assert err.detail["error_code"] == "PQC_PROVIDER_TIMEOUT"

        # Recovery -> 200
        state["mode"] = "ok"
        assert client.health()["status"] == "UP"

    def test_vajra_client_explicit_empty_secret_stays_unauthenticated(self, monkeypatch):
        from vajra_client import VajraClient
        import config as qcg_config

        monkeypatch.setattr(qcg_config, "VAJRA_TANTRA_SECRET", "configured-secret-should-not-leak")
        client = VajraClient(tantra_secret="")
        captured = {}

        def fake_req(method, endpoint, body=None, headers=None):
            captured["headers"] = headers or {}
            return 401, {"error": "UNAUTHORIZED"}, 1.0, None

        monkeypatch.setattr(client, "_request", fake_req)
        res = client.record_provenance({"trace_id": "t1"}, allow_unauthenticated=True)
        assert res.http_status == 401
        assert "Authorization" not in captured["headers"]

    def test_retry_after_http_date_malformed_urlerror_and_concurrency(self, monkeypatch):
        import concurrent.futures
        import io
        import urllib.error
        from datetime import datetime, timedelta, timezone
        from email.message import Message
        from email.utils import format_datetime
        from pqc_client import ICRPQCClient, ICRPQCError, _parse_retry_after

        future_dt = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=25), usegmt=True)
        parsed = _parse_retry_after(future_dt)
        assert parsed is not None and 15.0 <= parsed <= 30.0
        assert _parse_retry_after("not-a-date-or-number") is None

        # Concurrent 429 challenge calls should trip cooldown cleanly without throwing lock/race errors
        def fake_urlopen_429(*args, **kwargs):
            hdrs = Message()
            hdrs["Cf-Mitigated"] = "challenge"
            hdrs["Retry-After"] = future_dt
            raise urllib.error.HTTPError(
                url="https://icr.example.test/api/v1/pqc/health",
                code=429,
                msg="Too Many Requests",
                hdrs=hdrs,
                fp=io.BytesIO(b"<html>Just a moment...</html>"),
            )

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen_429)
        client = ICRPQCClient(base_url="https://icr.example.test")

        def hit():
            try:
                client.health()
            except ICRPQCError as exc:
                return exc.status_code, exc.detail.get("error_code")
            return 200, "OK"

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(lambda _: hit(), range(6)))
        assert all(code in (429, 503) and err == "PQC_UPSTREAM_CHALLENGE" for code, err in outcomes)

        # Reset cooldown and verify URLError (DNS/network) -> 503 PQC_PROVIDER_UNAVAILABLE
        client._cooldown_until = 0.0
        monkeypatch.setattr(
            "urllib.request.urlopen",
            lambda *a, **kw: (_ for _ in ()).throw(urllib.error.URLError("DNS resolution failed")),
        )
        try:
            client.health()
            raise AssertionError("Expected URLError -> 503")
        except ICRPQCError as err:
            assert err.status_code == 503
            assert err.detail["error_code"] == "PQC_PROVIDER_UNAVAILABLE"
