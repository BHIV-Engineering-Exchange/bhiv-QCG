import requests
import json

base_url = "http://127.0.0.1:8080"

print("--- 1. Testing Valid Bell State Submission ---")
valid_payload = {
    "workload": {
        "workload_id": "test-bell-verified",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];"
    },
    "workload_type": "QUANTUM",
    "shots": 1024
}
r1 = requests.post(f"{base_url}/hybrid/submit", json=valid_payload)
print(f"Status: {r1.status_code}")
d1 = r1.json()
exec_id = d1.get("response", {}).get("orchestrator_result", {}).get("provenance", {}).get("execution_id")
trace_id = d1.get("response", {}).get("orchestrator_result", {}).get("provenance", {}).get("trace_id")
print(f"Exec ID: {exec_id}, Trace ID: {trace_id}")

print("\n--- 2. Testing Invalid Syntax Submission (Should return HTTP 422) ---")
invalid_payload = {
    "workload": {
        "workload_id": "test-invalid",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "invalid_syntax; gate q[0];"
    },
    "workload_type": "QUANTUM",
    "shots": 1024
}
r2 = requests.post(f"{base_url}/hybrid/submit", json=invalid_payload)
print(f"Status: {r2.status_code} (Expected 422)")
print(f"Detail: {r2.text}")

print("\n--- 3. Testing Empty QASM Submission (Should return HTTP 422) ---")
empty_payload = {
    "workload": {
        "workload_id": "test-empty",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "   "
    },
    "workload_type": "QUANTUM",
    "shots": 1024
}
r3 = requests.post(f"{base_url}/hybrid/submit", json=empty_payload)
print(f"Status: {r3.status_code} (Expected 422)")
print(f"Detail: {r3.text}")

print("\n--- 4. Testing Certificate Lookup by exec_id ---")
if exec_id:
    r4 = requests.get(f"{base_url}/evidence/certificate/{exec_id}")
    print(f"Certificate Status: {r4.status_code} (Expected 200)")
    if r4.status_code == 200:
        cert_data = r4.json()
        print("Certificate Type:", cert_data.get("certificate_type"))
        print("Merkle Root:", cert_data.get("merkle_root"))
        print("Cryptography:", json.dumps(cert_data.get("cryptography"), indent=2))
        print("Chain Integrity:", json.dumps(cert_data.get("chain_integrity"), indent=2))
