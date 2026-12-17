import json
from urllib.request import Request, urlopen

URL = "http://localhost:8080"

def call(path, data=None):
    body = json.dumps(data or {}).encode()
    req = Request(URL + path, data=body, headers={"Content-Type": "application/json"})
    print(path, "->", json.load(urlopen(req)), "\n")

def push(scope, cid, payload):
    call("/v1/context", {"scope": scope, "context_id": cid, "version": 1, "payload": payload})

call("/v1/teardown")  # start clean
push("category", "dentists", {"slug": "dentists"})
push("merchant", "m1", {"category_slug": "dentists",
     "identity": {"name": "Dr. Meera's Dental Clinic"},
     "offers": [{"title": "Dental Cleaning @ Rs 299", "status": "active"}],
     "performance": {"views": 2410, "calls": 18, "delta_7d": {"calls_pct": -0.4}}})
push("trigger", "t1", {"kind": "perf_dip", "merchant_id": "m1", "payload": {}})
call("/v1/tick", {"available_triggers": ["t1"]})

for message in ["Ok lets do it", "Stop messaging me"]:
    print("Merchant says:", message)
    call("/v1/reply", {"conversation_id": "conv_m1_t1", "merchant_id": "m1", "message": message})
