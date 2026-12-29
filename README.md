# MedIntel AI — Hosted Demo Package

A browser-based medical-report assistance prototype. The existing single-file dashboard theme is preserved and served by the FastAPI backend at the same public URL.

> **Medical safety:** This is an educational/supportive demo, not a medical device or diagnostic service. It does not prescribe medicines, calculate doses, confirm medicine safety, or replace a clinician. Do not upload real patient records to a public demo unless you have the required consent, privacy controls, security review, and lawful basis.

## What is included

- Existing MedIntel AI HTML/CSS/JavaScript dashboard.
- FastAPI backend (`backend/app_v2.py`) as the canonical backend.
- PDF text extraction and OCR paths (PyMuPDF/pdfplumber/pypdf/Tesseract).
- Existing rule-based lab parsing, report summary and symptom triage.
- Existing Ollama integration as an optional local/external LLM dependency.
- Medicine precaution screen connected to the UI. It only flags a small set of predefined patterns; it is **not** a comprehensive drug interaction database and never returns a positive safety certification.
- Same-origin dashboard serving at `/`, health endpoint at `/health`, API docs at `/docs`.
- Docker and Render deployment configuration.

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

The app's LLM integration uses Ollama. Install Ollama on a machine that can be reached by the backend, pull the configured model, and set `OLLAMA_BASE_URL` and `OLLAMA_MODEL`. The default `http://localhost:11434` works only when Ollama runs on the same machine/container as the backend. It will **not** point to your laptop when the backend is hosted elsewhere. Do not expose an unauthenticated Ollama port to the public internet. If no Ollama service is configured, rule-based report analysis remains available while LLM chat/narrative is unavailable.

## Deploy with Render (Docker)

1. Push this project folder to a GitHub repository.
2. In Render, create a new Blueprint and select the repository containing `render.yaml`.
3. Review the generated `JWT_SECRET` and persistent disk configuration.
4. Set `OLLAMA_BASE_URL` only if you have a secure, reachable Ollama endpoint. Otherwise leave LLM features unavailable rather than exposing a local machine.
5. Deploy. Open the generated Render URL; the dashboard is served at the root path `/`.
6. Verify `/health`, `/docs`, report upload with a synthetic sample, and medicine precaution screen.

The included `render.yaml` uses a paid persistent disk plan. Hosting providers, plans, resource limits and OCR/model memory needs can change; confirm current pricing and quotas before deployment. This package does not create a hosted URL by itself: deployment requires your hosting account and repository authorization.

## Privacy defaults

- `STORE_REPORTS=false`: uploaded report text/results are not written to the database by the report storage helper.
- `STORE_CONVERSATIONS=false`: health chat content is not persisted.
- The bundled SQLite database from the original ZIP has deliberately been excluded because it contained pre-existing records. A clean database is created on first start.
- Account registration/login remains available. Use a unique secret and strong passwords. This is still a prototype and has not undergone a penetration test or independent security audit.

Do not turn report/chat persistence on for public use until user consent, per-user access control, retention/deletion, encryption, backups, audit logging and applicable legal requirements are implemented and reviewed.

## Supported upload types

PDF, common image formats (PNG/JPG/JPEG/TIFF/WEBP/BMP), and plain text/CSV/JSON/HTML/XML/Markdown. DOC/DOCX are not parsed by the current backend. Maximum upload size defaults to 15 MB.

## Important limitations

- The EHR Jupyter notebook and proposed Bio_ClinicalBERT/LLaVA-Med training pipeline are not connected to this hosted dashboard. No trained weights are included in this package.
- Medical-image interpretation (X-ray/MRI/CT/ECG) is not clinically validated and should not be represented as an automated diagnosis.
- Rule-based laboratory parsing may miss values, units, reference ranges or context. Always verify extracted values against the original report.
- Medicine precaution rules are intentionally limited and cannot detect all contraindications or interactions.
- Nearby-care maps depend on browser location permission and third-party services.
- Voice transcription backend is a placeholder; browser speech support varies.
- Authentication, report ownership, rate limiting, abuse protection and clinical validation require further work before any real-world patient use.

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

- [ ] `GET /health` returns `{"status":"healthy", ...}`.
- [ ] Dashboard opens at `/`.
- [ ] `/docs` loads.
- [ ] Upload a synthetic text PDF and confirm extraction.
- [ ] Upload a synthetic scanned report and confirm OCR (Tesseract installed).
- [ ] Medicine precaution screen calls `/prescription-safety` and shows its limitations.
- [ ] Symptom triage returns a response.
- [ ] Chat responds only when a reachable Ollama service/model is configured.
- [ ] Confirm report and conversation persistence remain disabled by default.

## License / clinical data

Check the license and permitted use of any external dataset, model weights, fonts, map tiles and clinical material before redistribution or deployment. Use synthetic or appropriately licensed de-identified test samples for demos.

## Development checks

The GitHub Actions workflow in `.github/workflows/ci.yml` compiles the backend, checks the embedded dashboard JavaScript, and runs API tests. Run the same checks locally with:

```bash
python -m py_compile backend/app_v2.py
pytest -q
```

The test suite uses synthetic report text only. A passing automated test suite confirms basic application paths, not medical accuracy, security certification, or readiness for real patient information.
