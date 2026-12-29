# MedIntel AI — Medical Report Intelligence Dashboard

**A browser-based healthcare-support prototype for exploring medical-report understanding, symptom triage, medicine precautions, nearby care discovery, and patient-facing health information.**

[![Deploy MedIntel AI to GitHub Pages](https://github.com/codernav01/medintel-ai/actions/workflows/pages.yml/badge.svg)](https://github.com/codernav01/medintel-ai/actions/workflows/pages.yml)
[![CI](https://github.com/codernav01/medintel-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/codernav01/medintel-ai/actions/workflows/ci.yml)

| Resource | Link |
|---|---|
| GitHub repository | [codernav01/medintel-ai](https://github.com/codernav01/medintel-ai) |
| GitHub Pages frontend | [https://codernav01.github.io/medintel-ai/](https://codernav01.github.io/medintel-ai/) |
| Deployment workflow | [GitHub Actions → Pages deployment](https://github.com/codernav01/medintel-ai/actions/workflows/pages.yml) |
| CI workflow | [GitHub Actions → CI](https://github.com/codernav01/medintel-ai/actions/workflows/ci.yml) |

> **Hosting model:** The public GitHub Pages URL is a static frontend preview. This repository is intentionally configured for GitHub-based static hosting; it does not use Render or a paid custom domain. GitHub Pages does not run the Python/FastAPI backend. Consequently, backend-dependent controls are not operational on the static Pages preview. See [Static preview vs. full local application](#static-preview-vs-full-local-application).

---

## 1. Project overview

MedIntel AI is a single-page dashboard prototype intended to bring several healthcare-support workflows into one interface. Its design emphasizes readable presentation, clear risk communication, and a separation between supportive information and professional medical decisions.

The interface includes sections for:

- Medical report intelligence and report text review.
- Patient profile context, including age, sex, weight, allergies, and other optional context fields.
- Symptom checker and urgency-oriented guidance.
- Emergency detection and emergency shortcuts.
- Medicine precaution screening.
- Nearby doctor, hospital, pharmacy, and emergency-care discovery.
- AI medical chatbot interface.
- Medical history and trend visualizations.
- Authentication and access-profile interface.
- Multilingual, voice, and accessibility controls.
- Report interpretation, extracted text, biomarkers, risk flags, and suggested next steps.
- PDF/report structure extraction interface.

These are interface capabilities and intended workflows. Their presence in the HTML dashboard must not be interpreted as proof of clinical accuracy, a trained medical AI model, or a working backend on GitHub Pages.

## 2. Live frontend preview

Open the project frontend:

**[Launch MedIntel AI on GitHub Pages](https://codernav01.github.io/medintel-ai/)**

The Pages deployment publishes the root `index.html` file through GitHub Actions. The page includes an on-screen notice explaining that the GitHub-only version has no Python/FastAPI server and that real medical records must not be uploaded.

### What works in the static preview?

The browser can render and navigate the dashboard layout, styling, client-side interface elements, and visual sections. Some browser-side or third-party functionality may depend on the user's browser, network connection, and external services.

### What does not work without a backend?

The static Pages deployment does not execute the FastAPI application. Therefore, API-dependent operations—including report upload and analysis, backend authentication, symptom triage, medicine checks, AI chat, server-generated exports, and SOS API actions—cannot be relied on in this GitHub-only preview.

Do not enter or upload real patient information. Use the static page to inspect the interface only.

## 3. Architecture

The project contains two separate execution layers:

| Layer | Technology | Responsibility |
|---|---|---|
| Static frontend | HTML, CSS, JavaScript | Dashboard layout, forms, charts, navigation, and browser interactions |
| Backend application | Python, FastAPI | API routes and server-side application workflows |
| Report processing | Python document/PDF and OCR libraries | Text extraction and report-processing paths in the backend |
| Optional language-model service | Ollama | Optional LLM-based chat/narrative integration when separately available |
| Static hosting | GitHub Pages + GitHub Actions | Publishes the frontend files only |
| Automated checks | GitHub Actions, pytest | Backend compilation, frontend JavaScript checks, and automated tests |

### Request flow

**GitHub Pages preview**

`Browser → GitHub Pages → index.html + browser assets`

There is no Python process behind the Pages site. Requests requiring FastAPI cannot be fulfilled by GitHub Pages.

**Local full-application setup**

`Browser → FastAPI application → backend processing / optional external services`

The local setup described below runs the backend and serves the application from the same local origin.

## 4. Technology stack

- **Frontend:** HTML5, CSS3, vanilla JavaScript.
- **Backend:** Python, FastAPI, Uvicorn.
- **Data/report processing:** Python libraries listed in `backend/requirements.txt`.
- **Visualization:** Chart.js.
- **Mapping:** Leaflet and external map/data services where configured.
- **Document processing:** PDF extraction and OCR-related dependencies available in the backend requirements.
- **Optional LLM:** Ollama, requiring a separately running and reachable service.
- **Hosting:** GitHub Pages for the static frontend.
- **Automation/testing:** GitHub Actions and pytest.

External browser libraries are loaded from their configured CDNs. Their availability is subject to the third-party provider and the visitor's network.

## 5. Run the full application locally

The full application requires Python and a running FastAPI backend. GitHub Pages itself cannot run these commands or host the backend process.

### Prerequisites

- Python 3.11 (recommended for the current project environment).
- Git.
- Tesseract OCR if you want to test OCR workflows that require it.
- Optional: Ollama and a downloaded model for the LLM-dependent features.

### Clone the repository

```bash
git clone https://github.com/codernav01/medintel-ai.git
cd medintel-ai
```

### Create a virtual environment

**Windows PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
```

### Configure environment variables

Copy `.env.example` to `.env` and set a strong, unique `JWT_SECRET` for local development. Review all environment options before starting the application. Never commit real secrets or credentials to Git.

### Start FastAPI

Run from the repository root:

```bash
uvicorn backend.app_v2:app --host 127.0.0.1 --port 8000 --reload
```

Then open:

- Dashboard: [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
- Health endpoint: [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)
- API documentation: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

The local backend may expose more functionality than the static GitHub Pages preview. Actual behavior still depends on correct environment configuration, installed dependencies, and external services.

## 6. Optional Ollama integration

The project includes an optional Ollama integration path. Ollama must run somewhere the backend can reach.

- A backend running locally can use an Ollama service on the same machine when configured accordingly.
- A backend hosted elsewhere cannot use `localhost` to reach Ollama on your personal computer.
- Do not expose an unauthenticated Ollama endpoint to the public internet.
- Without a reachable Ollama service and an installed model, LLM-dependent chat or narrative functionality is unavailable.

Ollama is not hosted by GitHub Pages.

## 7. GitHub Pages deployment

The repository includes a deployment workflow at `.github/workflows/pages.yml`.

### Deployment configuration

1. Open **Settings → Pages** in the repository.
2. Under **Build and deployment**, choose **GitHub Actions** as the source.
3. Push changes to the configured branch that modify `index.html`, `.nojekyll`, or the Pages workflow, or run the workflow manually from the Actions tab.
4. Open the [Pages deployment workflow](https://github.com/codernav01/medintel-ai/actions/workflows/pages.yml) and confirm that the latest run completed successfully.
5. Visit [https://codernav01.github.io/medintel-ai/](https://codernav01.github.io/medintel-ai/).

A successful source-code commit does not by itself prove that a deployment has completed. Check the workflow run before treating the public URL as available.

### Deployment scope

The workflow publishes the repository root as a static Pages artifact. It does not install Python packages, start Uvicorn, provision a database, or create an API server.

No paid domain or Render service is required for this static frontend deployment.

## 8. Privacy and medical safety

**MedIntel AI is an educational/supportive prototype, not a medical device, diagnostic service, or substitute for a qualified healthcare professional.**

- Do not use the project to diagnose a condition, prescribe medication, or determine a medicine dose.
- Do not assume that a medicine is safe because a precaution screen shows no warning.
- Do not upload real patient records to the public static demo.
- Use synthetic or properly de-identified sample data for demonstrations and testing.
- Do not enter personally identifiable or sensitive medical information into a public website.
- Before any real-world patient use, obtain appropriate legal/privacy review, informed consent where required, security testing, access controls, retention/deletion procedures, audit logging, and clinical validation.
- For urgent or emergency symptoms, contact local emergency services or seek immediate professional medical care. In India, emergency number 112 may be used.

The interface's medical wording, flags, and suggestions are not clinically validated recommendations.

## 9. Known limitations

1. **GitHub Pages is static hosting.** It cannot execute the FastAPI backend or provide server-side APIs.
2. **No live medical AI model is claimed.** The EHR notebook's proposed Bio_ClinicalBERT/LLaVA-Med training pipeline is not integrated into this dashboard, and no trained model weights are included as part of this frontend deployment.
3. **Medicine screening is limited.** Existing precaution rules cover only a small set of predefined patterns; they are not a comprehensive drug-interaction or contraindication database.
4. **Report extraction can be imperfect.** OCR and rule-based parsing may miss values, units, reference ranges, or context. Always verify extracted content against the original report.
5. **Medical image interpretation is not clinically validated.** Do not treat X-ray, MRI, CT, ECG, or other image-related interface elements as diagnostic output.
6. **External services can fail.** Map data, CDNs, geolocation, and optional language-model services depend on browser permissions, network access, and provider availability.
7. **Voice features vary by browser.** Speech recognition and synthesis support is not uniform across devices.
8. **Security is not certified.** Automated tests are not a penetration test, privacy audit, or clinical validation.

## 10. Project structure

```text
medintel-ai/
├── .github/
│   └── workflows/
│       ├── ci.yml
│       └── pages.yml
├── backend/
│   ├── app_v2.py
│   └── requirements.txt
├── frontend/
│   └── MedIntel_AI_Enterprise_Pro.html
├── tests/
├── scripts/
├── data/
├── uploads/
├── Dockerfile
├── .env.example
├── .nojekyll
├── index.html
├── pytest.ini
├── render.yaml
└── README.md
```

The root `index.html` is the GitHub Pages entry point. The `frontend/` directory retains the original dashboard HTML source. The FastAPI application is in `backend/app_v2.py`.

## 11. Development checks

Install the backend dependencies, activate the virtual environment, and run:

```bash
python -m py_compile backend/app_v2.py
pytest -q
```

The GitHub Actions CI workflow runs automated checks on repository changes. Passing tests indicate that the covered technical paths passed; they do not establish clinical correctness, production-grade security, or suitability for real patient data.

## 12. Current project status

| Area | Status |
|---|---|
| Dashboard HTML/CSS/JavaScript source | Included |
| Root GitHub Pages entry point | Included |
| GitHub Pages deployment workflow | Included |
| Static GitHub Pages hosting | Depends on successful Pages deployment |
| FastAPI backend source | Included in repository |
| Backend running on GitHub Pages | Not supported |
| Full backend workflows on public static preview | Not available |
| Local full-application run instructions | Documented |
| Clinical validation / medical-device certification | Not established |

---

## Disclaimer

MedIntel AI is provided for learning, prototyping, and interface demonstration only. It is not intended for diagnosis, treatment decisions, emergency decision-making, or replacement of professional medical advice. Use synthetic data for demonstrations. The project authors make no claim that its outputs are clinically accurate or safe for patient care.
