import requests
import json

payload = {
    "workload": {
        "workload_id": "test-1",
        "circuit_format": "OPENQASM_3",
        "qasm_payload": "OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[2] q;\nbit[2] c;\nh q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];"
    },
    "workload_type": "QUANTUM",
    "shots": 100
}

resp = requests.post("http://127.0.0.1:8080/hybrid/submit", json=payload)
print("Status:", resp.status_code)
data = resp.json()
print("Top keys:", list(data.keys()))
if "response" in data:
    resp_obj = data["response"]
    print("response keys:", list(resp_obj.keys()))
    if "orchestrator_result" in resp_obj:
        orch = resp_obj["orchestrator_result"]
        print("orch keys:", list(orch.keys()))
        print("stages keys:", list(orch.get("stages", {}).keys()))
        for sname, sval in orch.get("stages", {}).items():
            print(f"stage [{sname}]:", list(sval.keys()) if isinstance(sval, dict) else type(sval))
        print("provenance:", orch.get("provenance"))
