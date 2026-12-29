"""Basic live smoke tests. Run while the MedIntel API is running."""
import json
import urllib.request

BASE = "http://127.0.0.1:8000"


def request(path, method="GET", payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"} if data else {},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.status, response.read()


for path in ("/", "/health", "/api", "/docs"):
    status, body = request(path)
    print(f"PASS {path}: HTTP {status}, {len(body)} bytes")

status, body = request("/prescription-safety", "POST", {
    "medicines": ["ibuprofen"], "age": 30, "gender": "Female",
    "allergies": "", "pregnancy": "yes", "existing_conditions": ""
})
result = json.loads(body)
assert result["safe"] is None
assert result["screening_status"] == "limited_precaution_screen_only"
print("PASS /prescription-safety: limited-screen disclaimer returned")
