import requests
import json

payload = {
    "workload": {
        "workload_id": "test-invalid-1",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "invalid_syntax; gate q[0];"
    },
    "workload_type": "QUANTUM",
    "shots": 100
}

resp = requests.post("http://127.0.0.1:8080/hybrid/submit", json=payload)
print("Status:", resp.status_code)
data = resp.json()
print("Response data:")
print(json.dumps(data, indent=2)[:1000])
