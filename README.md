# MedIntel AI — Free Hosted Demo Package

A browser-based medical-report assistance prototype. The existing dashboard is served by the FastAPI backend at the same public URL. This repository is configured for a **free Render web service**; no paid domain is required.

> **Medical safety:** This is an educational/supportive demo, not a medical device or diagnostic service. It does not prescribe medicines, calculate doses, confirm medicine safety, or replace a clinician. Do not upload real patient records to a public demo. Use synthetic files only unless the required consent, privacy controls, security review, and lawful basis are in place.

## Deploy for ₹0 (one-time account setup required)

1. Sign in to [Render](https://render.com/) using the free plan.
2. In the Render dashboard choose **New → Blueprint**.
3. Connect GitHub and select `codernav01/medintel-ai`, branch `medintel-hosted-demo`.
4. Render reads `render.yaml`. Confirm the service plan is **Free**, then create/deploy the service.
5. Wait for the first build to finish. Open the generated `onrender.com` service URL. The dashboard is served at `/`, health at `/health`, and API docs at `/docs`.
6. Test with a synthetic PDF or image (maximum 15 MB).

**Important:** I cannot create the Render service inside your account or accept its GitHub authorization on your behalf. The repository is prepared, but the service does not exist until you complete the one-time account authorization and press deploy. Render assigns the final public URL after service creation; it cannot be truthfully supplied before that.

### Free-tier trade-offs

- The free web service may sleep after inactivity; the first visit after sleeping can take a while to start.
- The filesystem is ephemeral. The demo SQLite database is stored under `/tmp`; accounts and other database state can disappear after restart/redeploy. Do not rely on it for permanent storage.
- No persistent disk is configured, so this deployment does not incur the paid-disk cost.
- CPU/RAM and monthly usage are limited by the provider's free tier. If the service exceeds free-tier limits, it may become unavailable until limits reset or an upgrade is made. Do not upgrade if your requirement is strictly ₹0.
- The optional Ollama LLM integration is not hosted by this configuration. Report extraction and rule-based analysis are available subject to the free instance's resources; AI chat/narrative requires a separately reachable Ollama service and is not guaranteed in this free deployment.

## What is included

- Existing MedIntel AI HTML/CSS/JavaScript dashboard.
- FastAPI backend (`backend/app_v2.py`).
- PDF text extraction and OCR paths (PyMuPDF/pdfplumber/pypdf/Tesseract).
- Existing rule-based lab parsing, report summary and symptom triage.
- Existing Ollama integration as an optional external dependency.
- Medicine precaution screen connected to the UI. It flags only a small set of predefined patterns; it is **not** a comprehensive drug interaction database and cannot certify that a medicine is safe.
- Same-origin dashboard, health endpoint and API docs.
- Docker and free-tier Render Blueprint configuration.

## Run locally (Windows)

1. Install Python 3.11 and Tesseract OCR (English language pack).
2. Open a terminal in the project root.
3. Create and activate an environment:

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
```

4. Copy `.env.example` to `.env` and set a unique `JWT_SECRET`.
5. Start the backend from the project root:

```powershell
uvicorn backend.app_v2:app --host 127.0.0.1 --port 8000 --reload
```

6. Open `http://127.0.0.1:8000/`. API documentation is at `http://127.0.0.1:8000/docs`.

## Ollama / AI chat

The LLM integration uses Ollama. The default `http://localhost:11434` works only when Ollama runs on the same machine/container as the backend. It does **not** point to your laptop when the backend is hosted elsewhere. Do not expose an unauthenticated Ollama port publicly. If no Ollama service is configured, rule-based report analysis remains available while LLM chat/narrative is unavailable.

## Privacy defaults

- `STORE_REPORTS=false`: uploaded report text/results are not written to the database by the report storage helper.
- `STORE_CONVERSATIONS=false`: health chat content is not persisted.
- The bundled SQLite database from the original ZIP was excluded because it contained pre-existing records. A clean database is created on first start.
- Account registration/login is present, but free-tier database state is temporary. This prototype has not undergone a penetration test or independent security audit.

Do not enable report/chat persistence for public use until user consent, per-user access control, retention/deletion, encryption, backups, audit logging and applicable legal requirements are implemented and reviewed.

## Supported upload types

PDF, common image formats (PNG/JPG/JPEG/TIFF/WEBP/BMP), and plain text/CSV/JSON/HTML/XML/Markdown. DOC/DOCX are not parsed by the current backend. Maximum upload size defaults to 15 MB.

## Important limitations

- The EHR Jupyter notebook and proposed Bio_ClinicalBERT/LLaVA-Med training pipeline are not connected to this dashboard. No trained weights are included.
- Medical-image interpretation (X-ray/MRI/CT/ECG) is not clinically validated and must not be represented as diagnosis.
- Rule-based laboratory parsing may miss values, units, reference ranges or context. Verify extracted values against the original report.
- Medicine precaution rules are limited and cannot detect all contraindications or interactions.
- Nearby-care maps depend on browser location permission and third-party services.
- Voice transcription backend is a placeholder; browser speech support varies.
- Authentication, report ownership, rate limiting, abuse protection and clinical validation require further work before real-world patient use.

## Project structure

```text
medintel_project_layout/
├── backend/
│   ├── app_v2.py
│   └── requirements.txt
├── frontend/
│   └── MedIntel_AI_Enterprise_Pro.html
├── Dockerfile
├── render.yaml
├── .env.example
└── README.md
```

## Smoke-test checklist

- [ ] `GET /health` returns a healthy status.
- [ ] Dashboard opens at `/`.
- [ ] `/docs` loads.
- [ ] Upload a synthetic text PDF and confirm extraction.
- [ ] Upload a synthetic scanned report and confirm OCR (Tesseract installed).
- [ ] Medicine precaution screen shows its limitations.
- [ ] Symptom triage returns a response.
- [ ] Chat responds only when a reachable Ollama service/model is configured.
- [ ] Report and conversation persistence remain disabled by default.

## Development checks

The GitHub Actions workflow compiles the backend, checks embedded dashboard JavaScript, and runs API tests. Run locally with:

```bash
python -m py_compile backend/app_v2.py
pytest -q
```

Passing tests confirms basic application paths, not medical accuracy, security certification, or readiness for real patient information.
