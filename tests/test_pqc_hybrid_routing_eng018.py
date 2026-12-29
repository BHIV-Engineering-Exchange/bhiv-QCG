"""
BHIV-PQC-ENG-018: QCG Profile-Specific Key Routing, VAJRA Hybrid Classification & Studio UI State Tests
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import config
import web_server
from pqc_client import ICRPQCClient, ICRPQCError


def test_profile_specific_key_routing_never_cross_routes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "ICR_PQC_SIGNING_KEY_ID", "pk-dsa-only")
    monkeypatch.setattr(config, "ICR_PQC_HYBRID_KEY_ID", "pk-hybrid-only")

    assert ICRPQCClient._resolve_signing_key_id("PQC-ML-DSA-65") == "pk-dsa-only"
    assert ICRPQCClient._resolve_signing_key_id("HYBRID-ECDSA-P256-ML-DSA-65") == "pk-hybrid-only"
    assert ICRPQCClient._resolve_signing_key_id("CLASSICAL-ECDSA-P256") is None
    assert ICRPQCClient._resolve_signing_key_id("UNKNOWN-PROFILE") is None
    assert ICRPQCClient._resolve_signing_key_id("HYBRID-ECDSA-P256-ML-DSA-65", "pk-explicit") == "pk-explicit"


def test_h20_missing_hybrid_key_with_readonly_keystore_fails_safely(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config, "ICR_PQC_SIGNING_KEY_ID", "pk-dsa-only")
    monkeypatch.setattr(config, "ICR_PQC_KEM_KEY_ID", "pk-kem-only")
    monkeypatch.setattr(config, "ICR_PQC_HYBRID_KEY_ID", "")

    client = ICRPQCClient(base_url="http://127.0.0.1:9", execution_token="test-token")
    monkeypatch.setattr(client, "kem_encapsulate", lambda **kw: {"session_id": "s1", "ciphertext_b64": "Y3Q="})
    monkeypatch.setattr(client, "kem_decapsulate", lambda **kw: {"session_id": "s2", "decapsulated": True})
    monkeypatch.setattr(client, "kem_confirm", lambda **kw: {"confirmation_mac_hex": "aa", "confirmed": True})

    def fail_readonly(**kw):
        raise ICRPQCError(403, {"error_code": "KEYSTORE_READ_ONLY", "message": "read-only"})

    monkeypatch.setattr(client, "generate_key", fail_readonly)

    with pytest.raises(ICRPQCError) as exc:
        client.run_vertical_slice(
            payload={"op": "test"},
            sign_profile_id="HYBRID-ECDSA-P256-ML-DSA-65",
            minimum_classification="HYBRID",
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "HYBRID_KEY_NOT_CONFIGURED"


def test_vajra_hybrid_unsupported_classification(monkeypatch: pytest.MonkeyPatch):
    fake_vajra = MagicMock()
    fake_vajra.record_provenance.return_value = SimpleNamespace(
        status="FAILED",
        authenticated=True,
        http_status=400,
        error="UNSUPPORTED_PROFILE: Unsupported PQC signature profile",
    )
    monkeypatch.setattr(web_server.harness, "vajra_client", fake_vajra)
    monkeypatch.setattr(config, "VAJRA_ENABLED", True)

    res = web_server._anchor_pqc_envelope_to_vajra(
        {
            "trace_id": "t-1",
            "payload_sha256": "abc",
            "profile_id": "HYBRID-ECDSA-P256-ML-DSA-65",
            "signature_type": "EXPERIMENTAL_HYBRID_COMPOSITE_ECDSA_P256_ML_DSA_65",
            "key_id": "pk-hyb",
            "signature_b64": "c2ln",
            "public_key_b64": "cGs=",
            "payload": {"op": "test"},
        }
    )
    assert res["status"] == "VAJRA_HYBRID_VERIFICATION_UNSUPPORTED"
    assert res["hybrid_verified_by_icr"] is True
    assert res["live"] is False


def test_studio_pqc_panel_stale_state_guards():
    panel_js = Path("ui/js/pqc_panel.js").read_text(encoding="utf-8")
    assert "clearCurrentResult()" in panel_js
    assert "activeRequestSeq" in panel_js
    assert "lastSuccessfulRun" in panel_js
    assert "SECURITY TEST PASS: Classical downgrade blocked as expected" in panel_js
    assert "VAJRA_HYBRID_VERIFICATION_UNSUPPORTED" in panel_js
    assert "if (!this.currentRun)" in panel_js
