"""
scripts/run_kavach_e2e_window.py — Joint Live E2E Verification Script (3 Events Only)

Strictly follows Aryan Dias's Cyber-Kavach live check protocol:
  - Sends EXACTLY 3 events (1 VERIFIED, 1 INTEGRITY_HASH_MISMATCH, 1 DOWNGRADE_REJECTED)
  - All trace_ids begin with `qsutra-e2e-`
  - Includes `"e2e_check": true` in event metadata
  - Maps `execution_domain` -> `metadata.crypto_mode`, `envelope_id` -> `resource.resource_id`,
    and `canonical_digest` -> `resource.integrity_hash`
  - Defaults to --dry-run (prints exact payloads without touching live Cyber-Kavach).
  - Pass `--confirm-live` ONLY during the agreed live verification window with Aryan.
"""

import argparse
import hashlib
import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kavach_client import KavachClient, build_pqc_envelope_event
from pqc_client import ICRPQCClient, ICRPQCError


def build_three_real_e2e_events() -> list[dict]:
    """
    Execute real PQC operations against ICR to obtain authentic verified, tamper-rejected,
    and downgrade-rejected outcomes, then map into exactly 3 Canonical Security Events.
    """
    pqc = ICRPQCClient()
    run_tag = uuid.uuid4().hex[:8]

    trace_verify = f"qsutra-e2e-verify-{run_tag}"
    trace_tamper = f"qsutra-e2e-tamper-{run_tag}"
    trace_downgrade = f"qsutra-e2e-downgrade-{run_tag}"

    # 1. Real ML-KEM-768 + ML-DSA-65 + VAJRA verified slice
    slice_res = pqc.run_vertical_slice(
        payload={"operation": "q-sutra-live-e2e-check", "origin": "QCG-GATEWAY", "e2e_check": True},
        sign_profile_id="PQC-ML-DSA-65",
        minimum_classification="POST_QUANTUM",
        trace_id=trace_verify,
    )
    ev_verified = build_pqc_envelope_event(
        envelope=slice_res["vajra_envelope"],
        signature_info=slice_res["signature"],
        outcome_kind="VERIFIED",
        trace_id=trace_verify,
        reason_message="Live E2E verification passed (ML-KEM-768 + ML-DSA-65)",
        extra_metadata={"e2e_check": True},
    )

    # 2. Real tamper rejection check via ICR /api/v1/pqc/verify
    sig = slice_res["signature"]
    orig_payload = slice_res["vajra_envelope"].get("payload") or {"operation": "q-sutra-live-e2e-check"}
    tampered_payload = {**orig_payload, "_tampered_field": "E2E_INTEGRITY_CHECK"}
    tamper_res = pqc.verify(
        payload=tampered_payload,
        signature_b64=sig["signature_b64"],
        profile_id=sig["profile_id"],
        public_key_b64=sig["public_key_b64"],
        key_id=sig["key_id"],
        expected_digest=sig["payload_sha256"],
        minimum_classification="POST_QUANTUM",
        trace_id=trace_tamper,
    )
    if tamper_res.get("verified") is not False:
        raise RuntimeError(f"Expected tamper rejection from ICR, got: {tamper_res}")

    tamper_env = dict(slice_res["vajra_envelope"])
    tamper_env["verification_outcome"] = "DENIED_INTEGRITY_HASH_MISMATCH"
    ev_tamper = build_pqc_envelope_event(
        envelope=tamper_env,
        signature_info=sig,
        outcome_kind="TAMPER_REJECTED",
        trace_id=trace_tamper,
        reason_message=f"ICR rejected mutated payload: {tamper_res.get('reason', 'INTEGRITY_HASH_MISMATCH')}",
        extra_metadata={"e2e_check": True},
    )

    # 3. Real policy downgrade rejection check via ICR /api/v1/pqc/keys/generate
    downgrade_detail = {}
    try:
        pqc.generate_key(profile_id="CLASSICAL-ECDSA-P256", minimum_classification="POST_QUANTUM")
        raise RuntimeError("Expected 403 DOWNGRADE_REJECTED from ICR, but keygen succeeded!")
    except ICRPQCError as exc:
        if exc.status_code != 403:
            raise
        downgrade_detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}

    downgrade_digest = hashlib.sha256(
        json.dumps({"trace_id": trace_downgrade, "requested_profile": "CLASSICAL-ECDSA-P256"}, sort_keys=True).encode("utf-8")
    ).hexdigest()
    ev_downgrade = build_pqc_envelope_event(
        envelope={
            "envelope_id": f"policy-check-{run_tag}",
            "execution_domain": "SOFTWARE_CRYPTOGRAPHY",
            "algorithm_id": "ECDSA-P256",
            "profile_id": "CLASSICAL-ECDSA-P256",
            "profile_version": "1.0.0",
            "classification": "POST_QUANTUM",
            "canonical_digest": downgrade_digest,
            "verification_outcome": "DOWNGRADE_REJECTED",
        },
        outcome_kind="DOWNGRADE_REJECTED",
        trace_id=trace_downgrade,
        reason_message=downgrade_detail.get("message", "Classical profile disallowed under POST_QUANTUM policy"),
        extra_metadata={"e2e_check": True},
    )

    return [ev_verified, ev_tamper, ev_downgrade]


def main() -> int:
    parser = argparse.ArgumentParser(description="QCG -> Cyber-Kavach 3-event E2E verification runner")
    parser.add_argument(
        "--confirm-live",
        action="store_true",
        help="Actually push the 3 events to live Cyber-Kavach (ONLY use during agreed window with Aryan).",
    )
    args = parser.parse_args()

    events = build_three_real_e2e_events()
    print(f"Prepared {len(events)} Canonical Security Events (v1.0.0):")
    for idx, ev in enumerate(events, 1):
        print(
            f"  {idx}. trace_id={ev['trace_id']} | action={ev['action']} | "
            f"status={ev['outcome']['status']} | reason={ev['outcome']['reason_code']} | "
            f"resource_id={ev['resource']['resource_id']} | crypto_mode={ev['metadata']['crypto_mode']} | "
            f"e2e_check={ev['metadata'].get('e2e_check')}"
        )

    if not args.confirm_live:
        print("\n[DRY-RUN] No events sent to Cyber-Kavach. Re-run with --confirm-live during your agreed window.")
        print(json.dumps({"events": events, "baseline_events": []}, indent=2))
        return 0

    client = KavachClient()
    push_res = client.push_events(events)
    print("\n[LIVE PUSH RESPONSE]")
    print(json.dumps(push_res, indent=2))

    incidents = client.get_incidents()
    print("\n[KAVACH INCIDENTS]")
    print(json.dumps(incidents, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
