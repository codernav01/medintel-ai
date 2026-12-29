import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/medintel_pytest.db")
os.environ.setdefault("JWT_SECRET", "test-only-secret-not-for-production")
os.environ.setdefault("STORE_REPORTS", "false")
os.environ.setdefault("STORE_CONVERSATIONS", "false")

from fastapi.testclient import TestClient
from backend.app_v2 import app

client = TestClient(app)


def test_dashboard_and_health():
    assert client.get("/").status_code == 200
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/docs").status_code == 200


def test_limited_medicine_screen_disclaims_safety():
    response = client.post("/prescription-safety", json={
        "medicines": ["ibuprofen"], "age": 30, "gender": "Female",
        "allergies": "", "pregnancy": "yes", "existing_conditions": ""
    })
    assert response.status_code == 200
    body = response.json()
    assert body["safe"] is None
    assert body["screening_status"] == "limited_precaution_screen_only"
    assert any("Pregnancy review" in item for item in body["warnings"])


def test_medicine_screen_rejects_empty_list():
    response = client.post("/prescription-safety", json={
        "medicines": [], "age": 30, "gender": "Female"
    })
    assert response.status_code == 400


def test_history_and_export_disabled_by_default():
    assert client.get("/history").json()["records"] == []
    assert client.get("/export").status_code == 403


def test_text_report_upload():
    response = client.post(
        "/analyze-report",
        files={"file": ("synthetic-report.txt", b"Hemoglobin: 8.2 g/dL\\nGlucose: 110 mg/dL", "text/plain")},
        data={"patient_name": "Synthetic Demo", "age": "30", "gender": "Female"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body.get("extracted_text")
    assert body.get("lab_findings")
