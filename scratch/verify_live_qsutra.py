import requests
import json

base_url = "https://qsutra.blackholeinfiverse.com"

print("=== 1. GET /studio/ & /health/live & /quantum/backends ===")
for path in ["/studio/", "/health/live", "/health/ready", "/quantum/backends"]:
    r = requests.get(f"{base_url}{path}", timeout=15)
    print(f"GET {path} -> {r.status_code} ({len(r.content)} bytes)")
    if path in ("/health/live", "/quantum/backends"):
        print("  Body:", r.text[:250])

print("\n=== 2. Check Frontend Version (c4a1b72 fixes check) ===")
r_app = requests.get(f"{base_url}/studio/js/app.js", timeout=15)
r_idx = requests.get(f"{base_url}/studio/", timeout=15)
print("app.js has validateCircuit:", "validateCircuit" in r_app.text)
print("index.html has rel=icon:", 'rel="icon"' in r_idx.text)

print("\n=== 3. POST /hybrid/submit (Valid Bell State) ===")
valid_payload = {
    "workload": {
        "workload_id": "live-verify-bell",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];"
    },
    "workload_type": "QUANTUM",
    "shots": 1024
}
r_valid = requests.post(f"{base_url}/hybrid/submit", json=valid_payload, timeout=20)
print(f"Valid submit -> {r_valid.status_code}")
exec_id = None
if r_valid.status_code == 200:
    d1 = r_valid.json()
    orch = d1.get("response", {}).get("orchestrator_result", {})
    prov = orch.get("provenance", {})
    exec_id = prov.get("execution_id")
    counts = orch.get("stages", {}).get("execution", {}).get("result_payload", {}).get("counts")
    print(f"  exec_id={exec_id}, counts={counts}, merkle_root={prov.get('merkle_root')}")

print("\n=== 4. POST /hybrid/submit (Invalid Syntax - expects 422 if c4a1b72 deployed) ===")
invalid_payload = {
    "workload": {
        "workload_id": "live-verify-invalid",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "invalid_syntax; gate q[0];"
    },
    "workload_type": "QUANTUM",
    "shots": 1024
}
r_inv = requests.post(f"{base_url}/hybrid/submit", json=invalid_payload, timeout=20)
print(f"Invalid submit -> {r_inv.status_code}")
print("  Body:", r_inv.text[:300])

print("\n=== 5. GET /evidence/certificate/{exec_id} ===")
if exec_id:
    r_cert = requests.get(f"{base_url}/evidence/certificate/{exec_id}", timeout=15)
    print(f"Certificate lookup -> {r_cert.status_code}")
    print("  Body:", r_cert.text[:400])
