import json
from fastapi.testclient import TestClient
import web_server

client = TestClient(web_server.app)

print("=== 1. GET /pqc/health ===")
r_h = client.get("/pqc/health")
print("Status:", r_h.status_code)
print("Body:", json.dumps(r_h.json(), indent=2))

print("\n=== 2. POST /pqc/workflow/demo (Live ML-KEM-768 + ML-DSA-65 + VAJRA Envelope) ===")
r_w = client.post(
    "/pqc/workflow/demo",
    json={
        "payload": {"operation": "q-sutra-live-check", "origin": "QCG-GATEWAY"},
        "sign_profile_id": "PQC-ML-DSA-65",
        "minimum_classification": "POST_QUANTUM",
    },
)
print("Status:", r_w.status_code)
w_data = r_w.json()
print("Trace ID:", w_data.get("trace_id"))
print("Execution Domain:", w_data.get("execution_domain"))
print("Quantum Backend:", w_data.get("quantum_backend_status"))
print("KEM:", json.dumps(w_data.get("kem"), indent=2))
print("Signature verified:", w_data.get("signature", {}).get("verified"), "| Alg:", w_data.get("signature", {}).get("algorithm_id"))
env = w_data.get("vajra_envelope", {})
print("VAJRA Envelope ID:", env.get("envelope_id"), "| Merkle Root:", env.get("merkle_root"))
print("VAJRA Anchor Status:", json.dumps(w_data.get("vajra_anchor"), indent=2))

print("\n=== 3. Tamper Detection Check (POST /pqc/verify with mutated payload) ===")
sig = w_data.get("signature", {})
r_t = client.post(
    "/pqc/verify",
    json={
        "payload": {"operation": "q-sutra-live-check-TAMPERED", "origin": "QCG-GATEWAY"},
        "signature_b64": sig.get("signature_b64"),
        "profile_id": sig.get("profile_id"),
        "public_key_b64": sig.get("public_key_b64"),
        "key_id": sig.get("key_id"),
        "expected_digest": sig.get("payload_sha256"),
        "minimum_classification": "POST_QUANTUM",
    },
)
print("Tamper Verify Status:", r_t.status_code)
print("Tamper Verify Result:", json.dumps(r_t.json(), indent=2))

print("\n=== 4. Downgrade Rejection Check (CLASSICAL-ECDSA-P256 under POST_QUANTUM) ===")
r_d = client.post(
    "/pqc/keys/generate",
    json={"profile_id": "CLASSICAL-ECDSA-P256", "minimum_classification": "POST_QUANTUM"},
)
print("Downgrade Status:", r_d.status_code)
print("Downgrade Body:", json.dumps(r_d.json(), indent=2))
