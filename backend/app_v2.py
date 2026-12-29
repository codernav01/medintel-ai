"""
MedIntel AI â€” Upgraded Backend
Implements every fix from the Executive Summary:
  - Table-aware PDF extraction (pdfplumber)
  - Complete CBC / LFT / electrolyte NER with gender+age-adjusted reference ranges
  - Fixed build_summary (all labs, not just first 4)
  - Expanded rule engine (platelets, RBC, LFT, MCV, eGFR, etc.)
  - Structured Pydantic response model
  - Claude-powered narrative summary + multilingual output
  - Debug logging throughout
  - Graceful import fallbacks so missing optional deps don't crash the server
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Try dotenv â€” optional
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import requests
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session, sessionmaker

# â”€â”€ Logging â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s â€” %(message)s",
)
log = logging.getLogger("medintel")

# â”€â”€ Config â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
APP_NAME = "MedIntel AI Backend"
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./medintel.db")
JWT_SECRET = os.getenv("JWT_SECRET", "change-me-in-production")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))
DEFAULT_LANGUAGE = os.getenv("DEFAULT_LANGUAGE", "en-IN")

# â”€â”€ Local LLM (Ollama) config â”€â”€ replaces the old Anthropic-only integration.
# Run `ollama serve` locally (defaults to http://localhost:11434) and
# `ollama pull llama3.1` (or any model you prefer) before starting this app.
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1")
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))
OLLAMA_NUM_PREDICT = int(os.getenv("OLLAMA_NUM_PREDICT", "1100"))

ALLOWED_ORIGINS: List[str] = [
    o.strip()
    for o in os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:3000,http://localhost:5500,http://127.0.0.1:5500",
    ).split(",")
    if o.strip()
]

# â”€â”€ Database â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(120), unique=True, index=True, nullable=False)
    display_name = Column(String(200), nullable=True)
    email = Column(String(255), unique=True, index=True, nullable=True)
    role = Column(String(50), default="patient")
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class ReportRecord(Base):
    __tablename__ = "reports"
    id = Column(Integer, primary_key=True, index=True)
    patient_name = Column(String(200), index=True, nullable=True)
    report_type = Column(String(80), nullable=True)
    extracted_text = Column(Text, nullable=True)
    summary = Column(Text, nullable=True)
    severity = Column(String(40), nullable=True)
    payload = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class ConversationRecord(Base):
    __tablename__ = "conversations"
    id = Column(Integer, primary_key=True, index=True)
    patient_name = Column(String(200), index=True, nullable=True)
    role = Column(String(20), nullable=False)
    content = Column(Text, nullable=False)
    language = Column(String(20), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# â”€â”€ Pydantic models â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

class LabFinding(BaseModel):
    test: str
    value: Any
    status: str  # Normal | Low | Borderline | High | Critical
    note: str
    normal_range: Optional[str] = None
    unit: Optional[str] = None


class AnalysisResult(BaseModel):
    patient_name: Optional[str] = None
    document_type: str = "unknown"
    extracted_text: str
    structure_sections: List[str] = []
    summary: str
    severity: str
    emergency: bool
    emergency_hits: List[str] = []
    conditions: List[str] = []
    lab_findings: List[LabFinding] = []
    diet_advice: Dict[str, List[str]] = {}
    suggested_medicines: List[Dict[str, Any]] = []
    risks: List[str] = []
    actions: List[str] = []
    next_steps: List[str] = []
    medical_disclaimer: str
    safety_checks: Dict[str, bool] = {}
    nearby_hospitals: List[Dict[str, str]] = []
    multilingual_summary: Dict[str, str] = {}


class ChatRequest(BaseModel):
    query: str
    history: List[Dict[str, str]] = []
    language: str = "en"
    report_context: Optional[str] = None


class TriageRequest(BaseModel):
    symptoms: str
    age: int = 25
    gender: str = "Male"
    language: str = "en"


class SOSRequest(BaseModel):
    latitude: float
    longitude: float


class RegisterRequest(BaseModel):
    username: str
    password: str
    display_name: Optional[str] = None
    email: Optional[str] = None
    role: str = "patient"


class LoginRequest(BaseModel):
    username: str
    password: str


class PrescriptionSafetyRequest(BaseModel):
    medicines: List[str]
    age: int
    gender: str
    allergies: Optional[str] = None
    pregnancy: Optional[str] = "no"
    existing_conditions: Optional[str] = None


# â”€â”€ Helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def now_iso() -> str:
    return datetime.utcnow().isoformat()


def sha_password(password: str) -> str:
    """PBKDF2 password hash for newly created demo accounts."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return "pbkdf2_sha256$310000$" + salt.hex() + "$" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt_hex, digest_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


def safe_lower(text: Optional[str]) -> str:
    return (text or "").lower().strip()


# â”€â”€ FIX: Gender-/age-adjusted reference ranges â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Keys: "Male" | "Female" | "Child" | "any"
# Values: (low, high) â€” None means open-ended

REF_RANGES: Dict[str, Dict[str, Tuple[Optional[float], Optional[float]]]] = {
    "Glucose": {
        "any": (70.0, 99.0),          # fasting; â‰¥126 = diabetes, 100-125 = pre-diabetes
    },
    "HbA1c": {
        "any": (None, 5.7),
    },
    "Hemoglobin": {
        "Male":   (13.2, 16.6),
        "Female": (11.6, 15.0),
        "Child":  (11.0, 14.0),
        "any":    (11.0, 16.6),
    },
    "Hematocrit": {
        "Male":   (41.0, 53.0),
        "Female": (36.0, 46.0),
        "Child":  (33.0, 43.0),
        "any":    (33.0, 53.0),
    },
    "RBC": {
        "Male":   (4.5, 5.9),
        "Female": (4.0, 5.2),
        "Child":  (3.8, 5.2),
        "any":    (3.8, 5.9),
    },
    "WBC": {
        "any": (4.0, 11.0),           # Ã—10Â³/ÂµL
    },
    "Platelets": {
        "any": (150.0, 450.0),        # Ã—10Â³/ÂµL  (report often shows 150,000 â†’ normalise)
    },
    "MCV": {
        "any": (80.0, 100.0),
    },
    "MCH": {
        "any": (27.0, 33.0),
    },
    "MCHC": {
        "any": (32.0, 36.0),
    },
    "RDW": {
        "any": (11.5, 14.5),
    },
    "Creatinine": {
        "Male":   (0.7, 1.3),
        "Female": (0.5, 1.1),
        "Child":  (0.3, 0.7),
        "any":    (0.5, 1.3),
    },
    "Urea": {
        "any": (7.0, 20.0),           # mg/dL BUN
    },
    "Sodium": {
        "any": (135.0, 145.0),
    },
    "Potassium": {
        "any": (3.5, 5.1),
    },
    "Chloride": {
        "any": (98.0, 106.0),
    },
    "Calcium": {
        "any": (8.5, 10.2),
    },
    "ALT": {
        "Male":   (7.0, 56.0),
        "Female": (7.0, 45.0),
        "any":    (7.0, 56.0),
    },
    "AST": {
        "any": (10.0, 40.0),
    },
    "ALP": {
        "any": (44.0, 147.0),
    },
    "Bilirubin": {
        "any": (0.2, 1.2),
    },
    "Albumin": {
        "any": (3.5, 5.0),
    },
    "Total Protein": {
        "any": (6.0, 8.3),
    },
    "Cholesterol": {
        "any": (None, 200.0),
    },
    "Triglycerides": {
        "any": (None, 150.0),
    },
    "HDL": {
        "Male":   (40.0, None),
        "Female": (50.0, None),
        "any":    (40.0, None),
    },
    "LDL": {
        "any": (None, 100.0),
    },
    "TSH": {
        "any": (0.4, 4.0),
    },
    "T3": {
        "any": (80.0, 200.0),
    },
    "T4": {
        "any": (5.0, 12.0),
    },
    "Blood Pressure": {            # checked separately (systolic/diastolic)
        "any": (90.0, 120.0),
    },
}

UNIT_HINTS: Dict[str, str] = {
    "Glucose": "mg/dL", "HbA1c": "%", "Hemoglobin": "g/dL",
    "Hematocrit": "%", "RBC": "Ã—10â¶/ÂµL", "WBC": "Ã—10Â³/ÂµL",
    "Platelets": "Ã—10Â³/ÂµL", "MCV": "fL", "MCH": "pg", "MCHC": "g/dL",
    "RDW": "%", "Creatinine": "mg/dL", "Urea": "mg/dL",
    "Sodium": "mEq/L", "Potassium": "mEq/L", "Chloride": "mEq/L",
    "Calcium": "mg/dL", "ALT": "U/L", "AST": "U/L", "ALP": "U/L",
    "Bilirubin": "mg/dL", "Albumin": "g/dL", "Total Protein": "g/dL",
    "Cholesterol": "mg/dL", "Triglycerides": "mg/dL", "HDL": "mg/dL",
    "LDL": "mg/dL", "TSH": "mIU/L", "T3": "ng/dL", "T4": "Âµg/dL",
}


def _gender_key(profile: Dict[str, Any]) -> str:
    age_str = str(profile.get("age") or "")
    age = int(age_str) if age_str.isdigit() else 999
    if age <= 12:
        return "Child"
    g = safe_lower(profile.get("gender") or "")
    if "female" in g or "f" == g:
        return "Female"
    if "male" in g or "m" == g:
        return "Male"
    return "any"


def _ref_status(test: str, value: float, gender_key: str) -> Tuple[str, Optional[str]]:
    """Return (status, range_label) using gender/age-adjusted ranges."""
    entry = REF_RANGES.get(test)
    if not entry:
        return "Unknown", None
    lo, hi = entry.get(gender_key) or entry.get("any") or (None, None)
    range_str = f"{lo}â€“{hi}" if (lo is not None and hi is not None) else (
        f"<{hi}" if hi is not None else f">{lo}" if lo is not None else "N/A"
    )
    if lo is not None and value < lo:
        return "Low", range_str
    if hi is not None and value > hi:
        # Flag critically high
        crit_mult = {"Glucose": 300, "Creatinine": 5, "Potassium": 6, "Bilirubin": 10}
        if test in crit_mult and value >= crit_mult[test]:
            return "Critical", range_str
        return "High", range_str
    return "Normal", range_str


# â”€â”€ OCR & text extraction â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _read_text_from_file(upload: UploadFile) -> Tuple[str, bytes]:
    """Return (extracted_text, raw_bytes). Resets file pointer."""
    filename = (upload.filename or "").lower()
    raw = upload.file.read()
    upload.file.seek(0)

    if not raw:
        return "", raw

    if filename.endswith((".txt", ".csv", ".json", ".html", ".htm", ".xml", ".md")):
        try:
            return raw.decode("utf-8", errors="ignore"), raw
        except Exception:
            return raw.decode("latin-1", errors="ignore"), raw

    if filename.endswith(".pdf"):
        # FIX 1: Try pdfplumber tables first, then plain text, then OCR
        text = _extract_pdf_with_tables(raw)
        if text.strip():
            log.debug("PDF extracted via pdfplumber (%d chars)", len(text))
            return text, raw
        text = _extract_pdf_text(raw)
        if text.strip():
            log.debug("PDF extracted via pypdf (%d chars)", len(text))
            return text, raw
        text = _ocr_pdf_bytes(raw)
        log.debug("PDF OCR result (%d chars)", len(text))
        return text, raw

    if filename.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp")):
        text = _ocr_image_bytes(raw)
        log.debug("Image OCR result (%d chars)", len(text))
        return text, raw

    try:
        return raw.decode("utf-8", errors="ignore"), raw
    except Exception:
        return "", raw


def _extract_pdf_with_tables(pdf_bytes: bytes) -> str:
    """FIX: Table-aware extraction using pdfplumber (structured text preserves columns)."""
    try:
        import pdfplumber
        lines: List[str] = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page in pdf.pages:
                # 1. Extract tables with structure
                tables = page.extract_tables()
                for table in tables:
                    for row in table:
                        line = "  |  ".join(str(cell or "").strip() for cell in row if cell is not None)
                        if line.strip():
                            lines.append(line)
                # 2. Also get free-text outside tables
                plain = page.extract_text()
                if plain:
                    lines.append(plain)
        return "\n".join(lines)
    except ImportError:
        log.info("pdfplumber not installed â€” falling back to pypdf")
        return ""
    except Exception as exc:
        log.warning("pdfplumber error: %s", exc)
        return ""


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pdf_bytes))
        return "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    except Exception as exc:
        log.warning("pypdf error: %s", exc)
        return ""


def _ocr_image_bytes(image_bytes: bytes) -> str:
    try:
        from PIL import Image, ImageFilter
        import pytesseract
        img = Image.open(io.BytesIO(image_bytes)).convert("L")
        # light sharpening improves Tesseract accuracy
        img = img.filter(ImageFilter.SHARPEN)
        return pytesseract.image_to_string(img, config="--psm 6")
    except Exception as exc:
        log.warning("Image OCR error: %s", exc)
        return ""


def _ocr_pdf_bytes(pdf_bytes: bytes) -> str:
    try:
        from pdf2image import convert_from_bytes
        import pytesseract
        from PIL import ImageFilter
        images = convert_from_bytes(pdf_bytes, dpi=250)
        results = []
        for img in images[:15]:
            grey = img.convert("L").filter(ImageFilter.SHARPEN)
            results.append(pytesseract.image_to_string(grey, config="--psm 6"))
        return "\n".join(results).strip()
    except Exception as exc:
        log.warning("PDF OCR error: %s", exc)
        return ""


# â”€â”€ Section detector â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def extract_sections(text: str) -> List[str]:
    patterns = [
        ("Patient details", r"\b(patient|name|age|sex|gender|id)\b"),
        ("Vitals", r"\b(bp|blood pressure|pulse|hr|spo2|oxygen|temperature|temp)\b"),
        ("CBC / hematology", r"\b(hemoglobin|haemoglobin|hb|wbc|rbc|platelet|platelets|mcv|mch|mchc|rdw)\b"),
        ("Biochemistry", r"\b(glucose|blood sugar|hba1c|creatinine|urea|bun|sodium|potassium|alt|ast|alp|bilirubin|albumin|cholesterol|triglyceride|tsh)\b"),
        ("Prescription", r"\b(rx|prescription|tablet|tab\.|capsule|cap\.|syrup|ointment|dose|dosage|take|od|bd|tds|sos)\b"),
        ("Imaging / pathology", r"\b(x-ray|xray|ct|mri|ultrasound|scan|biopsy|pathology)\b"),
    ]
    found = [name for name, pat in patterns if re.search(pat, text or "", re.I)]
    return found or ["No clear section markers found"]


# â”€â”€ Lab parser â€” FIX: complete CBC + LFT + electrolytes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def parse_labs(text: str, profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Extract lab values with gender/age-adjusted reference ranges."""
    t = text or ""
    profile = profile or {}
    gk = _gender_key(profile)
    labs: List[Dict[str, Any]] = []
    seen: set = set()

    def add(test: str, raw_value: float, unit: Optional[str] = None, note_override: Optional[str] = None):
        if test in seen:
            return
        seen.add(test)
        # Normalise platelet scale (labs often report as 150000 not 150)
        value = raw_value
        if test == "Platelets" and raw_value > 1000:
            value = raw_value / 1000.0  # convert to Ã—10Â³/ÂµL
        status, ref = _ref_status(test, value, gk)
        note = note_override or _auto_note(test, value, status)
        unit_label = unit or UNIT_HINTS.get(test, "")
        labs.append({
            "test": test,
            "value": value,
            "status": status,
            "note": note,
            "normal_range": ref,
            "unit": unit_label,
        })
        log.debug("Lab parsed: %s = %s %s [%s]", test, value, unit_label, status)

    def _auto_note(test: str, value: float, status: str) -> str:
        notes = {
            "Glucose": {
                "High": "Diabetes-range or uncontrolled sugar. Confirm with HbA1c.",
                "Borderline": "Pre-diabetes range. Lifestyle modification advised.",
                "Normal": "Within normal range.",
            },
            "HbA1c": {
                "High": "Poorly controlled diabetes (â‰¥6.5%). Review medications and diet.",
                "Borderline": "Pre-diabetic range (5.7â€“6.4%). Monitor closely.",
            },
            "Hemoglobin": {
                "Low": "Anemia risk. Check iron, B12, folate.",
                "Borderline": "Low-normal Hb. Monitor; check iron stores.",
            },
            "Platelets": {
                "Low": "Thrombocytopenia. Risk of bleeding. Urgent review if <50.",
                "High": "Thrombocytosis. Rule out reactive cause.",
            },
            "WBC": {
                "High": "Possible infection, inflammation, or haematological disorder.",
                "Low": "Leukopenia. Check for viral illness, bone marrow suppression.",
            },
            "Creatinine": {
                "High": "Possible kidney impairment. Check eGFR, urine protein.",
                "Critical": "Severe kidney impairment. Urgent nephrology review.",
            },
            "ALT": {"High": "Liver stress. Check viral hepatitis, alcohol, medications."},
            "AST": {"High": "Liver or muscle damage. Correlate with ALT."},
            "Bilirubin": {"High": "Jaundice risk. Rule out haemolysis, liver disease."},
            "TSH": {
                "Low": "Possible hyperthyroidism. Check T3/T4.",
                "High": "Possible hypothyroidism. Consider levothyroxine review.",
            },
        }
        return notes.get(test, {}).get(status, "Review with clinician.")

    # â”€â”€ GLUCOSE â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:blood\s*sugar|glucose|bs|random\s+glucose|fasting\s+glucose)\s*[:=]?\s*(\d{2,3}(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Glucose", float(m.group(1).replace(",", ".")))

    # â”€â”€ HbA1c â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:hba1c|a1c|glycated\s+hb)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("HbA1c", float(m.group(1).replace(",", ".")))

    # â”€â”€ HAEMOGLOBIN â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:haemoglobin|hemoglobin|hgb?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Hemoglobin", float(m.group(1).replace(",", ".")))

    # â”€â”€ BLOOD PRESSURE â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:bp|blood\s*pressure)\s*[:=]?\s*(\d{2,3})\s*/\s*(\d{2,3})", t, re.I)
    if m:
        sys_, dia = int(m.group(1)), int(m.group(2))
        if sys_ >= 180 or dia >= 120:
            status = "Critical"
        elif sys_ >= 140 or dia >= 90:
            status = "High"
        elif sys_ >= 130 or dia >= 80:
            status = "Borderline"
        else:
            status = "Normal"
        note = {
            "Critical": "Hypertensive crisis â€” seek immediate care.",
            "High":     "Hypertension. Lifestyle + medication review needed.",
            "Borderline": "Elevated BP. Recheck and lifestyle advice.",
            "Normal":   "Within normal range.",
        }[status]
        seen.add("Blood Pressure")
        labs.append({
            "test": "Blood Pressure", "value": f"{sys_}/{dia}", "status": status,
            "note": note, "normal_range": "90/60 â€“ 120/80", "unit": "mmHg",
        })

    # â”€â”€ RBC â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:rbc\s*count|red\s*blood\s*cell(?:s)?|rbcs?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("RBC", float(m.group(1).replace(",", ".")))

    # â”€â”€ HEMATOCRIT â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:hct|pcv|hematocrit|haematocrit|packed\s+cell\s+volume)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Hematocrit", float(m.group(1).replace(",", ".")))

    # â”€â”€ WBC â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:wbc|white\s*blood\s*(?:cell|count)?|tlc|total\s+leucocyte)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        v = float(m.group(1).replace(",", "."))
        # If reported in cells/ÂµL (e.g. 8600), convert to Ã—10Â³
        if v > 100:
            v = v / 1000.0
        add("WBC", v)

    # â”€â”€ PLATELETS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:platelets?|plt|platelet\s+count)\s*[:=]?\s*(\d[\d,]*)\b", t, re.I)
    if m:
        add("Platelets", float(m.group(1).replace(",", "")))

    # â”€â”€ MCV â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"\bmcv\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("MCV", float(m.group(1).replace(",", ".")))

    # â”€â”€ MCH â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"\bmch\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("MCH", float(m.group(1).replace(",", ".")))

    # â”€â”€ MCHC â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"\bmchc\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("MCHC", float(m.group(1).replace(",", ".")))

    # â”€â”€ RDW â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"\brdw\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("RDW", float(m.group(1).replace(",", ".")))

    # â”€â”€ CREATININE â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:creatinine|creat|s\.creatinine)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Creatinine", float(m.group(1).replace(",", ".")))

    # â”€â”€ UREA / BUN â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:urea|bun|blood\s+urea(?:\s+nitrogen)?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Urea", float(m.group(1).replace(",", ".")))

    # â”€â”€ SODIUM â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:sodium|na\+?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Sodium", float(m.group(1).replace(",", ".")))

    # â”€â”€ POTASSIUM â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:potassium|k\+?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Potassium", float(m.group(1).replace(",", ".")))

    # â”€â”€ CHLORIDE â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:chloride|cl-?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Chloride", float(m.group(1).replace(",", ".")))

    # â”€â”€ CALCIUM â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    m = re.search(r"(?:calcium|ca\+?\+?)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", t, re.I)
    if m:
        add("Calcium", float(m.group(1).replace(",", ".")))

    # â”€â”€ LIVER FUNCTION TESTS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    for test, pat in [
        ("ALT", r"(?:alt|sgpt|alanine\s+(?:amino)?transferase)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("AST", r"(?:ast|sgot|aspartate\s+(?:amino)?transferase)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("ALP", r"(?:alp|alkaline\s+phosphatase)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("Bilirubin", r"(?:bilirubin|bil|total\s+bilirubin)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("Albumin", r"(?:albumin)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("Total Protein", r"(?:total\s+protein|tp)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
    ]:
        m = re.search(pat, t, re.I)
        if m:
            add(test, float(m.group(1).replace(",", ".")))

    # â”€â”€ LIPIDS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    for test, pat in [
        ("Cholesterol", r"(?:total\s+cholesterol|cholesterol)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("Triglycerides", r"(?:triglycerides?|tg)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("HDL", r"(?:hdl(?:\s*[-â€“]\s*c)?|hdl\s+cholesterol|good\s+cholesterol)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("LDL", r"(?:ldl(?:\s*[-â€“]\s*c)?|ldl\s+cholesterol|bad\s+cholesterol)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
    ]:
        m = re.search(pat, t, re.I)
        if m:
            add(test, float(m.group(1).replace(",", ".")))

    # â”€â”€ THYROID â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    for test, pat in [
        ("TSH", r"\btsh\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("T3",  r"\bt3\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
        ("T4",  r"\bt4\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b"),
    ]:
        m = re.search(pat, t, re.I)
        if m:
            add(test, float(m.group(1).replace(",", ".")))

    log.debug("Total labs parsed: %d", len(labs))
    return labs


# â”€â”€ Emergency detection â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

EMERGENCY_PATTERNS = [
    (r"chest\s*pain|chest\s*pressure|chest\s*tightness",          "Chest pain"),
    (r"left\s+arm\s+numb|jaw\s+pain|arm\s+numb",                  "Heart-attack pattern"),
    (r"shortness\s+of\s+breath|breathing\s+trouble|difficulty\s+breathing|can't\s+breathe", "Breathing difficulty"),
    (r"\bcold\s+sweat|sweating\b",                                 "Sweating"),
    (r"stroke|facial\s+droop|slurred\s+speech|face\s+drooping|one\s+side\s+weak|sudden\s+weakness", "Stroke signs"),
    (r"unconscious|loss\s+of\s+consciousness|fainted|seizure|convulsion", "Loss of consciousness / seizure"),
    (r"severe\s+bleeding|vomit\s*blood|hematemesis|black\s+stool|melaena", "Severe bleeding"),
    (r"anaphylaxis|anaphylactic|severe\s+allergy|throat\s+swelling",       "Anaphylaxis"),
    (r"blood\s+sugar\s+(?:very\s+)?low|hypoglycemia|hypo\s+episode",       "Severe hypoglycemia"),
]


def detect_emergency(text: str) -> Tuple[bool, List[str]]:
    hits = [label for pat, label in EMERGENCY_PATTERNS if re.search(pat, text or "", re.I)]
    return bool(hits), hits


# â”€â”€ Diet advice â€” FIX: structured avoid/recommend per condition â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def suggest_diet(text: str, labs: List[Dict[str, Any]], profile: Optional[Dict[str, Any]] = None) -> Dict[str, List[str]]:
    t = safe_lower(text)
    avoid: List[str] = []
    eat: List[str] = []
    tips: List[str] = []

    lab_map = {x["test"]: x for x in labs}

    glucose = lab_map.get("Glucose")
    hba1c   = lab_map.get("HbA1c")
    hb      = lab_map.get("Hemoglobin")
    creat   = lab_map.get("Creatinine")
    sodium  = lab_map.get("Sodium")
    potassium = lab_map.get("Potassium")
    chol    = lab_map.get("Cholesterol")
    trig    = lab_map.get("Triglycerides")
    bili    = lab_map.get("Bilirubin")
    alt     = lab_map.get("ALT")

    if (glucose and glucose["status"] in {"High", "Borderline"}) or \
       (hba1c and hba1c["status"] in {"High", "Borderline"}):
        avoid.extend(["Sweets and desserts", "Sugary drinks / soda / fruit juice",
                       "White rice in large portions", "White bread / maida",
                       "Potatoes and root vegetables in excess"])
        eat.extend(["Oats and whole grains", "Leafy vegetables (spinach, methi, karela)",
                    "Low-GI fruits (guava, berries)", "Lentils and legumes",
                    "Bitter gourd (karela) â€” may help lower sugar"])
        tips.append("Eat small frequent meals. Avoid skipping. Monitor fasting and post-meal glucose.")

    if hb and hb["status"] in {"Low", "Borderline"}:
        avoid.append("Tea / coffee immediately after meals (inhibits iron absorption)")
        eat.extend(["Iron-rich foods: spinach, drumstick leaves, beetroot, jaggery, dates",
                    "Vitamin C with meals (amla, lemon) to improve iron absorption",
                    "Animal protein if non-vegetarian: lean meat, eggs",
                    "Fortified cereals and pulses"])
        tips.append("Have iron supplements only if prescribed. Cook in iron kadhai if possible.")

    if creat and creat["status"] in {"High", "Critical"}:
        avoid.extend(["High-protein foods (reduce, don't eliminate)", "Excess salt / sodium",
                       "High-potassium foods if potassium is also high: banana, orange, potato"])
        eat.extend(["Low-potassium fruits: apple, grapes, papaya",
                    "Egg whites (low phosphorus protein)", "Controlled fluid intake as advised"])
        tips.append("Strictly follow nephrology dietary advice. No self-medication of NSAIDs.")

    if potassium and potassium["status"] == "High":
        avoid.extend(["Bananas, oranges, potatoes, tomatoes, avocado (high potassium)"])
        eat.extend(["Apples, berries, white rice, pasta (lower potassium options)"])

    if sodium and sodium["status"] == "High":
        avoid.extend(["Salt in cooking, pickles, papad, processed snacks"])
        eat.extend(["Fresh unprocessed food, herbs for flavour"])

    if chol and chol["status"] == "High" or trig and trig["status"] == "High":
        avoid.extend(["Fried foods, ghee in excess, red meat, egg yolks in excess",
                      "Full-fat dairy", "Bakery items (biscuits, cakes, puffs)"])
        eat.extend(["Oats, flaxseeds, walnuts, olive oil", "Fish (omega-3): salmon, mackerel, sardine",
                    "Fibre-rich vegetables and whole grains"])
        tips.append("Walk at least 30 min daily. Avoid smoking and alcohol.")

    if alt and alt["status"] == "High" or bili and bili["status"] == "High":
        avoid.extend(["Alcohol completely", "Fried and fatty foods", "Excess paracetamol / NSAIDs"])
        eat.extend(["Bitter gourd, garlic, turmeric (anti-inflammatory)",
                    "Light easily-digestible food: khichdi, dal, rice",
                    "Plenty of water and fresh fruit"])
        tips.append("No herbal supplements without medical guidance â€” some harm the liver.")

    if "vomit" in t or "food poisoning" in t or "diarrhea" in t:
        avoid.extend(["Spicy food, dairy, raw salads until recovered"])
        eat.extend(["ORS (oral rehydration solution)", "Khichdi, banana, toast (BRAT diet)",
                    "Coconut water for electrolytes"])
        tips.append("Hydrate first. Seek doctor if diarrhoea > 24 h or blood in stool.")

    if "fever" in t:
        avoid.append("Solid heavy food during high fever")
        eat.extend(["Warm fluids, soups, dal water", "Light meals: idli, khichdi, fruit"])
        tips.append("Monitor temperature every 4 h. Go to doctor if fever > 103Â°F or > 3 days.")

    if not avoid and not eat:
        eat.append("Balanced diet with vegetables, whole grains, protein and fluids.")
        tips.append("Avoid processed food. Eat home-cooked meals.")

    return {"avoid": avoid, "recommended": eat, "tips": tips}


# â”€â”€ Medicine safety â€” FIX: age/gender/pregnancy/allergy/condition-aware â”€â”€â”€â”€â”€â”€â”€â”€

def safe_medicines(profile: Dict[str, Any], findings: List[Dict[str, Any]], symptoms: str) -> List[Dict[str, Any]]:
    """Return non-prescriptive safety reminders; never recommend a drug or dose."""
    notes = [{
        "name": "No automated medicine recommendation",
        "usage": "This prototype does not select medicines or calculate doses.",
        "dosage": "Not provided. Confirm the medicine and dose with a licensed clinician or pharmacist.",
        "caution": "Do not start, stop, or change a prescribed medicine based on this report analysis.",
    }]
    if safe_lower(profile.get("allergy") or ""):
        notes.append({
            "name": "Allergy review required",
            "usage": "Check the exact active ingredient and formulation against the reported allergy.",
            "dosage": "Not assessed.",
            "caution": "Ask a pharmacist or prescribing clinician to verify before use.",
        })
    if any(x in safe_lower(profile.get("pregnancy") or "") for x in ("yes", "pregnant")):
        notes.append({
            "name": "Pregnancy review required",
            "usage": "A qualified clinician should review every medicine during pregnancy.",
            "dosage": "Not assessed.",
            "caution": "Do not self-start or discontinue medication without professional advice.",
        })
    return notes


def build_summary(labs: List[Dict[str, Any]], emergency: bool, severity: str) -> str:
    parts: List[str] = []
    if emergency:
        parts.append("ðŸš¨ Emergency red flags detected â€” seek immediate care.")
    # FIX: iterate all labs, not labs[:4]
    for lab in labs:
        if lab["status"] in {"High", "Low", "Critical", "Borderline"}:
            unit = lab.get("unit", "")
            value_str = f"{lab['value']} {unit}".strip()
            parts.append(f"{lab['test']} {value_str} â†’ {lab['status']}. {lab['note']}")
    if not parts:
        parts.append("No major red-flag pattern recognised from available text.")
    parts.append(f"Overall severity: {severity}.")
    return " | ".join(parts)


# â”€â”€ FIX: Expanded rule engine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def reason_on_report(text: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    text = text or ""
    labs = parse_labs(text, profile)
    emergency, emergency_hits = detect_emergency(text)
    conditions: List[str] = []
    risks: List[str] = []
    actions: List[str] = []

    lab_map = {x["test"]: x for x in labs}

    # â”€â”€ Glucose / diabetes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    gl = lab_map.get("Glucose")
    if gl:
        if gl["status"] == "High":
            conditions.extend(["Diabetes risk", "Hyperglycemia"])
            risks.append("Uncontrolled glucose â€” risk of complications")
            actions.append("Check fasting glucose + HbA1c. Physician review.")
        elif gl["status"] == "Borderline":
            conditions.append("Pre-diabetes range")
            actions.append("Lifestyle changes: diet and exercise.")

    # â”€â”€ HbA1c â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    a1c = lab_map.get("HbA1c")
    if a1c and a1c["status"] in {"High", "Borderline"}:
        conditions.append("Long-term glucose control concern")
        actions.append("Review anti-diabetic medications with physician.")

    # â”€â”€ Anaemia â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    hb = lab_map.get("Hemoglobin")
    rbc = lab_map.get("RBC")
    hct = lab_map.get("Hematocrit")
    mcv = lab_map.get("MCV")
    if hb and hb["status"] in {"Low", "Borderline"}:
        anaemia_type = ""
        if mcv and mcv["status"] == "Low":
            anaemia_type = "Microcytic (iron-deficiency likely)"
        elif mcv and mcv["status"] == "High":
            anaemia_type = "Macrocytic (B12/folate deficiency likely)"
        conditions.append(f"Anaemia risk {('â€” ' + anaemia_type) if anaemia_type else ''}")
        risks.append("Fatigue, breathlessness, reduced oxygen delivery")
        actions.extend(["CBC with peripheral smear", "Serum ferritin / iron studies",
                         "B12 and folate levels if MCV high", "Physician review"])
    if hct and hct["status"] == "Low" and "Anaemia risk" not in str(conditions):
        conditions.append("Low hematocrit â€” anaemia possible")
        actions.append("Repeat CBC. Check iron and B12.")
    if rbc and rbc["status"] == "Low":
        conditions.append("Reduced RBC count")

    # â”€â”€ Thrombocytopenia â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    plt = lab_map.get("Platelets")
    if plt:
        if plt["value"] < 50:
            conditions.append("Severe thrombocytopenia (<50Ã—10Â³) â€” critical")
            risks.append("High bleeding risk â€” urgent haematology review")
            actions.append("Emergency hospital evaluation for platelet count <50")
        elif plt["status"] == "Low":
            conditions.append("Thrombocytopenia")
            risks.append("Increased bleeding risk")
            actions.append("Repeat CBC, dengue NS1/IgM if febrile, bone marrow if chronic")
        elif plt["status"] == "High":
            conditions.append("Thrombocytosis â€” rule out reactive cause")

    # â”€â”€ Infection markers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    wbc = lab_map.get("WBC")
    if wbc:
        if wbc["status"] == "High":
            conditions.append("Leukocytosis â€” likely infection or inflammation")
            actions.append("Differential WBC count, CRP if available")
        elif wbc["status"] == "Low":
            conditions.append("Leukopenia â€” viral illness or bone marrow concern")
            actions.append("Physician review; rule out viral infection, autoimmune")

    # â”€â”€ Hypertension â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    bp = lab_map.get("Blood Pressure")
    if bp:
        if bp["status"] in {"High", "Critical"}:
            conditions.append("Hypertension concern")
            risks.append("Sustained high BP â€” cardiovascular / renal risk")
            actions.extend(["24-h BP monitoring", "Cardiologist / physician review",
                             "Low-sodium diet, reduce stress"])
        elif bp["status"] == "Borderline":
            conditions.append("Elevated BP â€” pre-hypertension")
            actions.append("Lifestyle modification: diet, exercise, reduce salt.")

    # â”€â”€ Kidney â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    creat = lab_map.get("Creatinine")
    urea  = lab_map.get("Urea")
    if creat and creat["status"] in {"High", "Critical"}:
        conditions.append("Kidney function concern (raised creatinine)")
        risks.append("Possible acute or chronic kidney disease")
        actions.extend(["eGFR calculation", "Urine protein/albumin", "Nephrology / physician review",
                         "Avoid NSAIDs and nephrotoxic drugs"])
    if urea and urea["status"] == "High" and "Kidney function concern" not in str(conditions):
        conditions.append("Raised BUN â€” dehydration or kidney issue")
        actions.append("Check creatinine and hydration status.")

    # â”€â”€ Electrolytes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    na = lab_map.get("Sodium")
    k  = lab_map.get("Potassium")
    if na and na["status"] != "Normal":
        conditions.append(f"{'Hypo' if na['status']=='Low' else 'Hyper'}natraemia")
        actions.append("Physician review of fluid/electrolyte balance")
    if k:
        if k["status"] == "High":
            conditions.append("Hyperkalaemia â€” cardiac risk")
            risks.append("High potassium can cause dangerous arrhythmias")
            actions.append("Urgent cardiology / physician review")
        elif k["status"] == "Low":
            conditions.append("Hypokalaemia â€” muscle weakness risk")
            actions.append("Potassium supplement or dietary correction under supervision")

    # â”€â”€ Liver â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    alt = lab_map.get("ALT")
    ast = lab_map.get("AST")
    bili = lab_map.get("Bilirubin")
    if alt and alt["status"] == "High" or ast and ast["status"] == "High":
        conditions.append("Liver enzyme elevation")
        risks.append("Possible hepatitis, NAFLD, or drug-induced liver injury")
        actions.extend(["Hepatitis B & C serology", "Ultrasound abdomen", "Hepatologist review"])
    if bili and bili["status"] == "High":
        conditions.append("Hyperbilirubinaemia â€” jaundice risk")
        actions.append("LFT panel, hepatitis workup, physician review")

    # â”€â”€ Lipids â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    chol = lab_map.get("Cholesterol")
    trig = lab_map.get("Triglycerides")
    ldl  = lab_map.get("LDL")
    if any(x and x["status"] == "High" for x in [chol, trig, ldl]):
        conditions.append("Dyslipidaemia â€” cardiovascular risk")
        risks.append("Increased risk of heart disease and stroke")
        actions.extend(["Dietary modification", "Exercise", "Cardiologist / physician review"])

    # â”€â”€ Thyroid â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    tsh = lab_map.get("TSH")
    if tsh:
        if tsh["status"] == "High":
            conditions.append("Possible hypothyroidism")
            actions.append("Free T3/T4 and endocrinologist review")
        elif tsh["status"] == "Low":
            conditions.append("Possible hyperthyroidism")
            actions.append("Free T3/T4, anti-TPO antibodies, endocrinologist review")

    # â”€â”€ Symptom patterns â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    low = safe_lower(text)
    if re.search(r"dengue|platelet|viral fever", low):
        conditions.append("Viral / dengue-like illness")
        actions.append("Dengue NS1 antigen and IgM serology. CBC trend with platelet watch.")
    if re.search(r"vomit|vomiting|diarrhea|diarrhoea|food poisoning", low):
        conditions.append("Gastroenteritis / food poisoning possible")
        actions.append("ORS, stool culture if chronic, physician review if bloody stools")

    severity = ("Emergency" if emergency
                else "Critical"  if any(x.get("status") == "Critical" for x in labs)
                else "High"      if any(x.get("status") == "High" for x in labs)
                else "Moderate"  if any(x.get("status") in {"Borderline", "Low"} for x in labs)
                else "Low")

    if emergency:
        actions = ["Seek emergency care immediately â€” call 112",
                   "Use ambulance / SOS â€” do not delay for home treatment"] + actions

    if not conditions:
        conditions.append("No strong diagnostic pattern recognised from available text")

    return {
        "extracted_text": text,
        "summary": build_summary(labs, emergency, severity),
        "severity": severity,
        "emergency": emergency,
        "emergency_hits": emergency_hits,
        "conditions": list(dict.fromkeys(conditions))[:10],
        "lab_findings": labs,
        "diet_advice": suggest_diet(text, labs, profile),
        "suggested_medicines": safe_medicines(profile, labs, text),
        "risks": list(dict.fromkeys(risks))[:8],
        "actions": list(dict.fromkeys(actions))[:10],
        "next_steps": list(dict.fromkeys(actions))[:10],
        "structure_sections": extract_sections(text),
        "medical_disclaimer": "Supportive AI only â€” NOT a substitute for a qualified doctor.",
        "safety_checks": {
            "age_checked":      bool(profile.get("age")),
            "weight_checked":   bool(profile.get("weight")),
            "allergy_checked":  bool(profile.get("allergy")),
            "pregnancy_checked": bool(profile.get("pregnancy")),
            "history_checked":  bool(profile.get("medicalHistory") or profile.get("medical_history")),
            "gender_adjusted_ranges": gk != "any" if (gk := _gender_key(profile)) else False,
        },
    }



# -----------------------------------------------------------------------------
# Enterprise OCR + structured report intelligence upgrade layer
# This block intentionally overrides a few earlier helper functions while keeping
# the public API shape compatible with the current single-page frontend.
# -----------------------------------------------------------------------------

_LAST_EXTRACTION_META: Dict[str, Any] = {}
_legacy_parse_labs = parse_labs
_legacy_reason_on_report = reason_on_report
_legacy_read_text_from_file = _read_text_from_file

REPORT_CLASSIFIERS: Dict[str, List[str]] = {
    "CBC": ["hemoglobin", "haemoglobin", "wbc", "rbc", "platelet", "mcv", "mch", "mchc", "rdw", "cbc"],
    "LFT": ["bilirubin", "sgpt", "sgot", "alt", "ast", "alkaline phosphatase", "albumin", "protein", "lft"],
    "KFT": ["creatinine", "urea", "bun", "egfr", "uric acid", "kidney", "renal", "kft"],
    "Lipid": ["cholesterol", "triglyceride", "hdl", "ldl", "vldl", "lipid"],
    "Thyroid": ["thyroid", "tsh", "t3", "t4", "ft3", "ft4"],
    "Diabetes": ["glucose", "blood sugar", "fasting", "ppbs", "hba1c", "a1c", "diabetes"],
    "Urine": ["urine", "pus cells", "rbc/hpf", "albumin urine", "ketone", "specific gravity"],
    "Electrolytes": ["sodium", "potassium", "chloride", "calcium", "magnesium", "phosphorus"],
    "Vitamins": ["vitamin d", "25-oh", "b12", "folate", "ferritin"],
    "Tumor Markers": ["psa", "cea", "ca 125", "ca-125", "ca 19-9", "afp", "beta hcg"],
}

BIOMARKER_SPECS: Dict[str, Dict[str, Any]] = {
    "Hemoglobin": {"aliases": ["hemoglobin", "haemoglobin", "hb", "hgb"], "unit": "g/dL", "group": "CBC"},
    "RBC": {"aliases": ["rbc count", "red blood cell", "rbc"], "unit": "10^6/uL", "group": "CBC"},
    "WBC": {"aliases": ["wbc", "tlc", "total leucocyte", "white blood cell"], "unit": "10^3/uL", "group": "CBC"},
    "Platelets": {"aliases": ["platelets", "platelet count", "plt"], "unit": "10^3/uL", "group": "CBC"},
    "MCV": {"aliases": ["mcv"], "unit": "fL", "group": "CBC"},
    "MCH": {"aliases": ["mch"], "unit": "pg", "group": "CBC"},
    "MCHC": {"aliases": ["mchc"], "unit": "g/dL", "group": "CBC"},
    "RDW": {"aliases": ["rdw"], "unit": "%", "group": "CBC"},
    "ALT": {"aliases": ["alt", "sgpt"], "unit": "U/L", "group": "LFT"},
    "AST": {"aliases": ["ast", "sgot"], "unit": "U/L", "group": "LFT"},
    "ALP": {"aliases": ["alp", "alkaline phosphatase"], "unit": "U/L", "group": "LFT"},
    "Bilirubin": {"aliases": ["bilirubin", "total bilirubin"], "unit": "mg/dL", "group": "LFT"},
    "Albumin": {"aliases": ["albumin"], "unit": "g/dL", "group": "LFT"},
    "Total Protein": {"aliases": ["total protein"], "unit": "g/dL", "group": "LFT"},
    "Creatinine": {"aliases": ["creatinine", "s.creatinine", "serum creatinine"], "unit": "mg/dL", "group": "KFT"},
    "Urea": {"aliases": ["urea", "bun", "blood urea nitrogen"], "unit": "mg/dL", "group": "KFT"},
    "eGFR": {"aliases": ["egfr", "estimated gfr"], "unit": "mL/min/1.73m2", "group": "KFT", "range": (90.0, None)},
    "Uric Acid": {"aliases": ["uric acid"], "unit": "mg/dL", "group": "KFT", "range": (3.5, 7.2)},
    "Cholesterol": {"aliases": ["total cholesterol", "cholesterol"], "unit": "mg/dL", "group": "Lipid"},
    "Triglycerides": {"aliases": ["triglycerides", "tg"], "unit": "mg/dL", "group": "Lipid"},
    "HDL": {"aliases": ["hdl", "hdl cholesterol"], "unit": "mg/dL", "group": "Lipid"},
    "LDL": {"aliases": ["ldl", "ldl cholesterol"], "unit": "mg/dL", "group": "Lipid"},
    "TSH": {"aliases": ["tsh"], "unit": "mIU/L", "group": "Thyroid"},
    "T3": {"aliases": ["t3", "total t3"], "unit": "ng/dL", "group": "Thyroid"},
    "T4": {"aliases": ["t4", "total t4"], "unit": "ug/dL", "group": "Thyroid"},
    "Glucose": {"aliases": ["glucose", "fasting glucose", "random glucose", "blood sugar", "fbs", "rbs"], "unit": "mg/dL", "group": "Diabetes"},
    "HbA1c": {"aliases": ["hba1c", "a1c", "glycated hb"], "unit": "%", "group": "Diabetes"},
    "Sodium": {"aliases": ["sodium", "na"], "unit": "mEq/L", "group": "Electrolytes"},
    "Potassium": {"aliases": ["potassium", "k"], "unit": "mEq/L", "group": "Electrolytes"},
    "Chloride": {"aliases": ["chloride", "cl"], "unit": "mEq/L", "group": "Electrolytes"},
    "Calcium": {"aliases": ["calcium", "ca"], "unit": "mg/dL", "group": "Electrolytes"},
    "Vitamin D": {"aliases": ["vitamin d", "25-oh vitamin d", "25 hydroxy vitamin d"], "unit": "ng/mL", "group": "Vitamins", "range": (30.0, 100.0)},
    "Vitamin B12": {"aliases": ["vitamin b12", "b12"], "unit": "pg/mL", "group": "Vitamins", "range": (200.0, 900.0)},
    "Ferritin": {"aliases": ["ferritin"], "unit": "ng/mL", "group": "Vitamins", "range": (30.0, 400.0)},
    "PSA": {"aliases": ["psa", "prostate specific antigen"], "unit": "ng/mL", "group": "Tumor Markers", "range": (None, 4.0)},
    "CEA": {"aliases": ["cea"], "unit": "ng/mL", "group": "Tumor Markers", "range": (None, 5.0)},
    "CA-125": {"aliases": ["ca 125", "ca-125"], "unit": "U/mL", "group": "Tumor Markers", "range": (None, 35.0)},
    "Urine Pus Cells": {"aliases": ["pus cells", "pus cell"], "unit": "/hpf", "group": "Urine", "range": (None, 5.0)},
    "Urine RBC": {"aliases": ["urine rbc", "rbc/hpf"], "unit": "/hpf", "group": "Urine", "range": (None, 2.0)},
}


def _extract_numeric_value(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(value or ""))
    return float(m.group(0).replace(",", ".")) if m else None


def _range_label(low: Optional[float], high: Optional[float]) -> str:
    if low is not None and high is not None:
        return f"{low}-{high}"
    if high is not None:
        return f"<{high}"
    if low is not None:
        return f">{low}"
    return ""


def _status_for_spec(name: str, value: float, profile: Dict[str, Any], spec: Dict[str, Any]) -> Tuple[str, str]:
    if "range" in spec:
        low, high = spec["range"]
        label = _range_label(low, high)
        if low is not None and value < low:
            return "Low", label
        if high is not None and value > high:
            return "High", label
        return "Normal", label
    status, ref = _ref_status(name, value, _gender_key(profile))
    return status, ref or ""


def classify_report(text: str, labs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    low = safe_lower(text)
    scores: Dict[str, int] = {}
    for report_type, keywords in REPORT_CLASSIFIERS.items():
        scores[report_type] = sum(1 for keyword in keywords if keyword in low)
    for lab in labs or []:
        group = lab.get("category") or lab.get("group")
        if group:
            scores[group] = scores.get(group, 0) + 2
    matched = [name for name, score in sorted(scores.items(), key=lambda item: item[1], reverse=True) if score > 0]
    top = matched[0] if matched else "Unknown"
    confidence = min(0.98, 0.35 + (scores.get(top, 0) * 0.12)) if top != "Unknown" else 0.2
    return {"document_type": top, "matched_types": matched, "confidence": round(confidence, 2), "scores": scores}


def _enhance_image_variants(image_bytes: bytes) -> List[Any]:
    variants: List[Any] = []
    try:
        from PIL import Image, ImageFilter, ImageOps
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        gray = ImageOps.grayscale(image)
        variants.append(gray.filter(ImageFilter.SHARPEN))
        try:
            import cv2
            import numpy as np
            arr = np.array(gray)
            denoised = cv2.fastNlMeansDenoising(arr, None, 18, 7, 21)
            thresh = cv2.adaptiveThreshold(denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11)
            variants.append(Image.fromarray(thresh))
        except Exception as exc:
            log.info("OpenCV enhancement skipped: %s", exc)
    except Exception as exc:
        log.warning("Image enhancement failed: %s", exc)
    return variants


def _run_tesseract_ocr(image_bytes: bytes) -> Tuple[str, float]:
    best = ""
    try:
        import pytesseract
        variants = _enhance_image_variants(image_bytes)
        for image in variants:
            text = pytesseract.image_to_string(image, config="--oem 3 --psm 6")
            if len(text.strip()) > len(best.strip()):
                best = text
        return best.strip(), 0.78 if best.strip() else 0.0
    except Exception as exc:
        log.info("Tesseract OCR unavailable: %s", exc)
        return "", 0.0


def _run_easyocr(image_bytes: bytes) -> Tuple[str, float]:
    try:
        import easyocr
        import numpy as np
        from PIL import Image
        reader = easyocr.Reader(["en"], gpu=False)
        arr = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
        rows = reader.readtext(arr, detail=1, paragraph=False)
        text = "\n".join(str(row[1]) for row in rows if len(row) >= 2).strip()
        confidences = [float(row[2]) for row in rows if len(row) >= 3]
        confidence = sum(confidences) / len(confidences) if confidences else 0.0
        return text, round(confidence, 2)
    except Exception as exc:
        log.info("EasyOCR unavailable: %s", exc)
        return "", 0.0


def _ocr_image_bytes(image_bytes: bytes) -> str:
    engines = []
    tess_text, tess_conf = _run_tesseract_ocr(image_bytes)
    engines.append({"engine": "tesseract", "chars": len(tess_text), "confidence": tess_conf})
    easy_text, easy_conf = _run_easyocr(image_bytes)
    engines.append({"engine": "easyocr", "chars": len(easy_text), "confidence": easy_conf})
    candidates = [tess_text, easy_text]
    text = max(candidates, key=lambda item: len(item.strip()), default="").strip()
    _LAST_EXTRACTION_META.update({"ocr_engines": engines, "opencv_enhancement": True, "selected_engine": max(engines, key=lambda e: e["chars"])["engine"] if engines else None})
    return text


def _extract_pdf_with_pymupdf(pdf_bytes: bytes) -> str:
    try:
        import fitz
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        return "\n".join(page.get_text("text") for page in doc).strip()
    except Exception as exc:
        log.info("PyMuPDF text extraction skipped: %s", exc)
        return ""


def _ocr_pdf_bytes(pdf_bytes: bytes) -> str:
    pages: List[str] = []
    try:
        import fitz
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        for page_index in range(min(15, len(doc))):
            page = doc[page_index]
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            pages.append(_ocr_image_bytes(pix.tobytes("png")))
        return "\n".join(x for x in pages if x.strip()).strip()
    except Exception as exc:
        log.info("PyMuPDF PDF OCR skipped, trying pdf2image: %s", exc)
    try:
        from pdf2image import convert_from_bytes
        results = []
        for image in convert_from_bytes(pdf_bytes, dpi=250)[:15]:
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            results.append(_ocr_image_bytes(buf.getvalue()))
        return "\n".join(x for x in results if x.strip()).strip()
    except Exception as exc:
        log.warning("PDF OCR failed: %s", exc)
        return ""


def _read_text_from_file(upload: UploadFile) -> Tuple[str, bytes]:
    global _LAST_EXTRACTION_META
    _LAST_EXTRACTION_META = {"filename": upload.filename or "", "engines": []}
    filename = (upload.filename or "").lower()
    raw = upload.file.read()
    upload.file.seek(0)
    if not raw:
        return "", raw
    if filename.endswith((".txt", ".csv", ".json", ".html", ".htm", ".xml", ".md")):
        _LAST_EXTRACTION_META["engines"].append({"engine": "direct-text", "chars": len(raw)})
        return raw.decode("utf-8", errors="ignore"), raw
    if filename.endswith(".pdf"):
        candidates = [
            ("pdfplumber", _extract_pdf_with_tables(raw)),
            ("pymupdf", _extract_pdf_with_pymupdf(raw)),
            ("pypdf", _extract_pdf_text(raw)),
            ("ocr", _ocr_pdf_bytes(raw)),
        ]
        _LAST_EXTRACTION_META["engines"] = [{"engine": name, "chars": len(text or "")} for name, text in candidates]
        name, text = max(candidates, key=lambda item: len((item[1] or "").strip()))
        _LAST_EXTRACTION_META["selected_engine"] = name
        return (text or "").strip(), raw
    if filename.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp")):
        text = _ocr_image_bytes(raw)
        return text, raw
    return raw.decode("utf-8", errors="ignore"), raw


def _line_evidence(text: str, start: int) -> str:
    left = text.rfind("\n", 0, start) + 1
    right = text.find("\n", start)
    if right == -1:
        right = len(text)
    return re.sub(r"\s+", " ", text[left:right]).strip()[:240]


def _parse_structured_biomarkers(text: str, profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    profile = profile or {}
    results: List[Dict[str, Any]] = []
    seen: set = set()
    unit_pattern = r"(mg/dL|g/dL|mEq/L|mmol/L|U/L|IU/L|mIU/L|ng/mL|pg/mL|ng/dL|ug/dL|fL|pg|%|/hpf|10\^3/uL|10\^6/uL)?"
    range_pattern = r"(?:\s+(?:ref(?:erence)?\s*range|normal\s*range|range)?\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?))?"
    for name, spec in BIOMARKER_SPECS.items():
        aliases = sorted(spec["aliases"], key=len, reverse=True)
        alias_regex = "|".join(re.escape(alias) for alias in aliases)
        pattern = rf"\b({alias_regex})\b\s*[:=|\-]*\s*(?:result\s*)?(\d+(?:[.,]\d+)?)\s*{unit_pattern}{range_pattern}"
        for match in re.finditer(pattern, text or "", re.I):
            value = float(match.group(2).replace(",", "."))
            key = (name, value)
            if key in seen:
                continue
            seen.add(key)
            unit = (match.group(3) or spec.get("unit") or UNIT_HINTS.get(name) or "").strip()
            ref_low = _extract_numeric_value(match.group(4)) if match.lastindex and match.group(4) else None
            ref_high = _extract_numeric_value(match.group(5)) if match.lastindex and match.group(5) else None
            if ref_low is not None or ref_high is not None:
                ref = _range_label(ref_low, ref_high)
                if ref_low is not None and value < ref_low:
                    status = "Low"
                elif ref_high is not None and value > ref_high:
                    status = "High"
                else:
                    status = "Normal"
            else:
                status, ref = _status_for_spec(name, value, profile, spec)
            evidence = _line_evidence(text, match.start())
            confidence = 0.88 if evidence else 0.72
            results.append({
                "test": name,
                "biomarker": name,
                "value": value,
                "unit": unit,
                "normal_range": ref,
                "reference_range": ref,
                "status": status,
                "confidence": confidence,
                "evidence": evidence,
                "category": spec.get("group", "General"),
                "note": _auto_structured_note(name, status),
            })
            break
    return results


def _auto_structured_note(name: str, status: str) -> str:
    if status == "Normal":
        return "Within the configured reference range."
    if status == "Unknown":
        return "Reference range unavailable; verify with the lab report."
    notes = {
        "Glucose": "Correlate with fasting status and HbA1c.",
        "HbA1c": "Reflects average glucose control over roughly 3 months.",
        "Creatinine": "Kidney function marker; review eGFR and urine protein.",
        "Potassium": "Abnormal potassium can affect heart rhythm.",
        "Hemoglobin": "Low values suggest anaemia workup if clinically relevant.",
        "Platelets": "Very low values need urgent review, especially with fever or bleeding.",
        "ALT": "Liver enzyme elevation needs clinical correlation.",
        "AST": "May rise with liver or muscle injury.",
        "TSH": "Thyroid interpretation should include Free T3/T4.",
    }
    return notes.get(name, "Review this abnormal result with a clinician.")


def _normalize_lab_record(lab: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    name = lab.get("biomarker") or lab.get("test") or "Unknown"
    value = lab.get("value")
    unit = lab.get("unit") or UNIT_HINTS.get(name, "")
    ref = lab.get("reference_range") or lab.get("normal_range") or ""
    status = lab.get("status") or "Unknown"
    return {
        **lab,
        "test": name,
        "biomarker": name,
        "value": value,
        "unit": unit,
        "reference_range": ref,
        "normal_range": ref,
        "status": status,
        "confidence": float(lab.get("confidence") or 0.74),
        "evidence": lab.get("evidence") or "Parsed from report text by rules engine.",
        "category": lab.get("category") or BIOMARKER_SPECS.get(name, {}).get("group", "General"),
    }


def parse_labs(text: str, profile: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    profile = profile or {}
    legacy = [_normalize_lab_record(item, profile) for item in _legacy_parse_labs(text, profile)]
    structured = _parse_structured_biomarkers(text, profile)
    by_name: Dict[str, Dict[str, Any]] = {}
    for item in legacy + structured:
        name = item.get("test") or item.get("biomarker")
        if not name:
            continue
        current = by_name.get(name)
        if current is None or float(item.get("confidence") or 0) >= float(current.get("confidence") or 0):
            by_name[name] = _normalize_lab_record(item, profile)
    return list(by_name.values())


def reason_on_report(text: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    payload = _legacy_reason_on_report(text, profile)
    labs = parse_labs(text, profile)
    emergency, emergency_hits = detect_emergency(text)
    classification = classify_report(text, labs)
    payload["lab_findings"] = labs
    payload["biomarkers"] = labs
    payload["document_type"] = classification["document_type"]
    payload["report_classification"] = classification
    payload["structured_parsers"] = {name: any(lab.get("category") == name for lab in labs) for name in REPORT_CLASSIFIERS}
    payload["emergency"] = bool(payload.get("emergency") or emergency)
    payload["emergency_hits"] = list(dict.fromkeys((payload.get("emergency_hits") or []) + emergency_hits))
    payload["summary"] = build_summary(labs, payload["emergency"], payload.get("severity", "Low"))
    payload["diet_advice"] = suggest_diet(text, labs, profile)
    payload["suggested_medicines"] = safe_medicines(profile, labs, text)
    payload["model_version"] = "medintel-rule-ocr-ensemble-v3"
    payload["model_capabilities"] = [
        "EasyOCR", "Tesseract", "PyMuPDF", "pdfplumber", "OpenCV enhancement",
        "CBC", "LFT", "KFT", "Lipid", "Thyroid", "Diabetes", "Urine",
        "Electrolytes", "Vitamins", "Tumor Markers", "clinical reasoning",
        "emergency detection", "medicine safety", "diet recommendation",
    ]
    return payload


def create_access_token(subject: str, extra: Optional[Dict[str, Any]] = None) -> str:
    try:
        from jose import jwt
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"JWT support missing: {exc}")
    expires = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"sub": subject, "exp": expires, "iat": datetime.utcnow()}
    if extra:
        payload.update(extra)
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> Dict[str, Any]:
    try:
        from jose import JWTError, jwt
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"JWT decode failed: {exc}")


def get_current_user(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    payload = decode_access_token(authorization.split(" ", 1)[1].strip())
    username = payload.get("sub")
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def _reports_pdf_bytes(records: List[Dict[str, Any]]) -> bytes:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        from reportlab.lib import colors
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF export requires reportlab: {exc}")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    story: List[Any] = [Paragraph("MedIntel AI Report Export", styles["Title"]), Spacer(1, 12)]
    table_data = [["ID", "Patient", "Type", "Severity", "Date"]]
    for row in records:
        table_data.append([str(row.get("id", "")), row.get("patient", ""), row.get("type", ""), row.get("severity", ""), row.get("date", "")[:19]])
    table = Table(table_data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2563eb")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#dbe4f0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
    ]))
    story.append(table)
    story.append(Spacer(1, 12))
    story.append(Paragraph("Supportive AI only. Not a substitute for a qualified doctor.", styles["Normal"]))
    doc.build(story)
    return buf.getvalue()

def language_hint(lang: Optional[str]) -> str:
    lang = (lang or DEFAULT_LANGUAGE).lower()
    if lang.startswith("hi"):
        return "à¤¯à¤¹ à¤•à¥‡à¤µà¤² à¤¸à¤¹à¤¾à¤¯à¤• à¤œà¤¾à¤¨à¤•à¤¾à¤°à¥€ à¤¹à¥ˆà¥¤ à¤•à¥ƒà¤ªà¤¯à¤¾ à¤¡à¥‰à¤•à¥à¤Ÿà¤° à¤•à¥€ à¤¸à¤²à¤¾à¤¹ à¤…à¤µà¤¶à¥à¤¯ à¤²à¥‡à¤‚à¥¤"
    if lang.startswith("bn"):
        return "à¦à¦Ÿà¦¿ à¦¶à§à¦§à§ à¦¸à¦¹à¦¾à¦¯à¦¼à¦• à¦¤à¦¥à§à¦¯à¥¤ à¦¡à¦¾à¦•à§à¦¤à¦¾à¦°à§‡à¦° à¦ªà¦°à¦¾à¦®à¦°à§à¦¶ à¦¨à¦¿à¦¨à¥¤"
    if lang.startswith("ta"):
        return "à®‡à®¤à¯ à®‰à®¤à®µà®¿ à®¤à®•à®µà®²à¯ à®®à®Ÿà¯à®Ÿà¯à®®à¯. à®®à®°à¯à®¤à¯à®¤à¯à®µà®°à¯ à®†à®²à¯‹à®šà®©à¯ˆà®¯à¯ˆà®ªà¯ à®ªà¯†à®±à®µà¯à®®à¯."
    if lang.startswith("kn"):
        return "à²‡à²¦à³ à²¸à²¹à²¾à²¯à²• à²®à²¾à²¹à²¿à²¤à²¿ à²®à²¾à²¤à³à²°. à²µà³ˆà²¦à³à²¯à²° à²¸à²²à²¹à³† à²ªà²¡à³†à²¯à²¿à²°à²¿."
    return "This is supportive information only. Always consult a qualified doctor."


def maybe_store_report(db: Session, patient_name: Optional[str], report_type: Optional[str], payload: Dict[str, Any]) -> None:
    if os.getenv("STORE_REPORTS", "false").lower() != "true":
        return
    try:
        rec = ReportRecord(
            patient_name=patient_name or "Unknown",
            report_type=report_type or "unknown",
            extracted_text=payload.get("extracted_text", "")[:4000],
            summary=payload.get("summary", ""),
            severity=payload.get("severity", ""),
            payload=payload,
        )
        db.add(rec)
        db.commit()
    except Exception as exc:
        log.warning("Could not store report: %s", exc)
        db.rollback()


# â”€â”€ Local LLM (Ollama) helpers â”€â”€ replaces the old Claude-only integration â”€â”€â”€â”€

def _ollama_available() -> bool:
    try:
        r = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=4)
        return r.status_code == 200
    except Exception:
        return False


def _ollama_chat(messages: List[Dict[str, str]], *, temperature: float = 0.4,
                  num_predict: int = OLLAMA_NUM_PREDICT) -> str:
    """Call a local Ollama server's /api/chat endpoint and return the reply text."""
    resp = requests.post(
        f"{OLLAMA_BASE_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": num_predict},
        },
        timeout=OLLAMA_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    content = (data.get("message") or {}).get("content", "").strip()
    if not content:
        raise RuntimeError(f"Empty response from Ollama model '{OLLAMA_MODEL}'")
    return content


LANGUAGE_INSTRUCTIONS = {
    "hi": "Respond ONLY in Hindi (Devanagari script). Use simple, everyday language a non-medical person can follow.",
    "bn": "Respond ONLY in Bengali.",
    "ta": "Respond ONLY in Tamil.",
    "kn": "Respond ONLY in Kannada.",
}


def ollama_clinical_summary(text: str, labs: List[Dict[str, Any]], profile: Dict[str, Any],
                             language: str = "en") -> str:
    """Generate a detailed, structured clinical narrative using a local Ollama model.

    Returns "" if Ollama isn't reachable or the model call fails, so callers can
    gracefully fall back to the rule-based summary.
    """
    if not _ollama_available():
        log.warning("Ollama not reachable at %s â€” falling back to rule-based summary.", OLLAMA_BASE_URL)
        return ""

    try:
        lang_instruction = LANGUAGE_INSTRUCTIONS.get(language, "Respond in clear, plain English.")

        lab_lines = "\n".join(
            f"- {l['test']}: {l['value']} {l.get('unit', '')} "
            f"(reference: {l.get('reference_range') or l.get('normal_range') or 'n/a'}) "
            f"â†’ status: {l['status']}. Rule-engine note: {l.get('note', '')}"
            for l in labs
        ) or "No structured lab values were parsed from this document."

        system = (
            "You are a senior clinical AI assistant embedded in an Indian patient-facing "
            "medical report reader. You explain lab reports thoroughly but safely: you "
            "never invent numbers that weren't given to you, never write a prescription "
            "or exact drug dosage, and never give false reassurance about a genuinely "
            "abnormal result. You write in full, well-organized detail rather than a "
            "one-line summary, because patients want to understand *why* a value matters."
        )

        prompt = f"""{lang_instruction}

PATIENT PROFILE
- Age: {profile.get('age', 'unknown')}
- Gender: {profile.get('gender', 'unknown')}
- Weight: {profile.get('weight', 'unknown')}
- Known allergies: {profile.get('allergy', 'none reported')}
- Pregnancy: {profile.get('pregnancy', 'no')}
- Existing conditions: {profile.get('existing_conditions', 'none reported')}

STRUCTURED LAB FINDINGS (already extracted by an OCR + rules pipeline; treat these as
ground truth, do not re-derive numbers from the raw text below)
{lab_lines}

RAW EXTRACTED REPORT TEXT (for context only, may contain OCR noise)
\"\"\"{text[:3000]}\"\"\"

Write a detailed clinical summary using EXACTLY this structure, with the section headers
in bold on their own line:

**Overview** â€” 2-3 sentences on what kind of report this is and the general picture.

**Key Findings** â€” one short paragraph or bullet per abnormal/borderline lab value (skip
this section only if every value is normal, in which case say so explicitly). For each
finding explain: the value and how far it is from the reference range, what that
biomarker reflects physiologically, and why the deviation matters clinically.

**Risk Assessment** â€” connect the findings together (if multiple abnormal values suggest
a pattern, e.g. metabolic syndrome, renal stress, anemia workup) and state the overall
severity in plain terms.

**Recommended Next Steps** â€” concrete, prioritized actions (which specialist to see,
which repeat/confirmatory tests to ask for, lifestyle changes), ordered most urgent first.

**Disclaimer** â€” one sentence stating this is AI-assisted supportive information, not a
diagnosis, and a licensed doctor must be consulted, especially before any medication or
treatment change.

Do not invent lab values that are not present above. Do not write specific drug dosages.
Be thorough and specific rather than generic â€” refer to the actual test names and values
given."""

        return _ollama_chat(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
        )
    except Exception as exc:
        log.warning("Ollama clinical summary failed: %s", exc)
        return ""


# â”€â”€ FastAPI â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

app = FastAPI(title=APP_NAME, version="2.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


FRONTEND_FILE = Path(__file__).resolve().parent.parent / "frontend" / "MedIntel_AI_Enterprise_Pro.html"


@app.get("/", include_in_schema=False)
def dashboard():
    if FRONTEND_FILE.exists():
        return FileResponse(FRONTEND_FILE)
    return JSONResponse({"status": "ok", "app": APP_NAME, "message": "Frontend file not found"}, status_code=503)


@app.get("/api")
def root() -> Dict[str, Any]:
    return {"status": "ok", "app": APP_NAME, "version": "2.1.0", "dashboard": "/", "docs": "/docs"}


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "healthy", "timestamp": now_iso()}


# â”€â”€ MAIN: analyze-report â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.post("/analyze-report")
async def analyze_report(
    file: UploadFile = File(...),
    patient_name: str = Form(""),
    age: str = Form(""),
    gender: str = Form(""),
    weight: str = Form(""),
    allergy: str = Form(""),
    pregnancy: str = Form("no"),
    medical_history: str = Form(""),
    existing_conditions: str = Form(""),
    language: str = Form("en"),
    latitude: str = Form(""),
    longitude: str = Form(""),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    profile = {
        "patientName": patient_name, "age": age, "gender": gender,
        "weight": weight, "allergy": allergy, "pregnancy": pregnancy,
        "medicalHistory": medical_history, "existing_conditions": existing_conditions,
    }

    # â”€â”€ Extract text â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    extracted_text = ""
    try:
        extracted_text, raw_bytes = _read_text_from_file(file)
    except Exception as exc:
        log.error("File read failed: %s", exc)
        raise HTTPException(status_code=400, detail="The uploaded document could not be read")

    max_upload_mb = int(os.getenv("MAX_UPLOAD_MB", "15"))
    if len(raw_bytes) > max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File is too large. Maximum upload size is {max_upload_mb} MB.")
    extracted_text = extracted_text.strip() or "No text extracted from document."
    log.info("Extracted text (first 200): %s", extracted_text[:200])

    # â”€â”€ Reason â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    payload = reason_on_report(extracted_text, profile)
    payload["extraction"] = dict(_LAST_EXTRACTION_META)
    payload["ocr_metadata"] = dict(_LAST_EXTRACTION_META)
    log.debug("Labs found: %s", [l["test"] for l in payload["lab_findings"]])

    # â”€â”€ Local LLM (Ollama) narrative summary â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    # `payload["summary"]` was set above by the fast rule-based engine (short,
    # one-line-per-finding). Keep that as a "quick_summary" fallback, but when the
    # local LLM is reachable, promote its detailed structured narrative to be the
    # primary `summary` field, since that's what the frontend displays first.
    payload["quick_summary"] = payload["summary"]
    ai_summary = ollama_clinical_summary(extracted_text, payload["lab_findings"], profile, language)
    if ai_summary:
        payload["ai_narrative"] = ai_summary
        payload["summary"] = ai_summary
    payload["multilingual_disclaimer"] = language_hint(language)

    # â”€â”€ Nearby hospitals â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    if latitude and longitude:
        lat, lng = latitude, longitude
        speciality_query = "+".join((payload["conditions"][0] if payload["conditions"] else "general physician").split()[:2])
        payload["nearby_hospitals"] = [
            {"name": f"Search {payload['conditions'][0] if payload['conditions'] else 'General Physician'} near you",
             "maps_url": f"https://www.google.com/maps/search/{speciality_query}+doctor/@{lat},{lng},14z",
             "type": "specialist"},
            {"name": "Nearest Emergency Hospital",
             "maps_url": f"https://www.google.com/maps/search/emergency+hospital/@{lat},{lng},14z",
             "type": "emergency"},
            {"name": "Nearest Pharmacy",
             "maps_url": f"https://www.google.com/maps/search/pharmacy+medical+store/@{lat},{lng},14z",
             "type": "pharmacy"},
            {"name": "Nearest Pathology Lab",
             "maps_url": f"https://www.google.com/maps/search/pathology+diagnostic+lab/@{lat},{lng},14z",
             "type": "lab"},
        ]

    # â”€â”€ Store in DB â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    sections = extract_sections(extracted_text)
    report_type = sections[0] if sections else "unknown"
    maybe_store_report(db, patient_name, report_type, payload)

    return payload


# â”€â”€ Alias â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/analyze")
async def analyze_alias(
    file: UploadFile = File(...),
    patient_name: str = Form(""),
    age: str = Form(""),
    gender: str = Form(""),
    weight: str = Form(""),
    allergy: str = Form(""),
    pregnancy: str = Form("no"),
    medical_history: str = Form(""),
    existing_conditions: str = Form(""),
    language: str = Form("en"),
    latitude: str = Form(""),
    longitude: str = Form(""),
    db: Session = Depends(get_db),
):
    # Reset file pointer before re-routing
    file.file.seek(0)
    return await analyze_report(
        file=file, patient_name=patient_name, age=age, gender=gender,
        weight=weight, allergy=allergy, pregnancy=pregnancy,
        medical_history=medical_history, existing_conditions=existing_conditions,
        language=language, latitude=latitude, longitude=longitude, db=db,
    )


# â”€â”€ Chat â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/chat")
def chat(req: ChatRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    if not _ollama_available():
        return {
            "response": (
                f"AI chat requires a local Ollama server running at {OLLAMA_BASE_URL}. "
                f"Start it with `ollama serve` and make sure the model '{OLLAMA_MODEL}' is "
                f"pulled (`ollama pull {OLLAMA_MODEL}`), then try again."
            )
        }

    try:
        lang_instruction = LANGUAGE_INSTRUCTIONS.get(req.language, "Reply in clear English.")

        system = f"""You are MedIntel AI, a compassionate Indian medical assistant.
{lang_instruction}
Remember: you are NOT a doctor and cannot prescribe exact drug dosages. Always end with
'Consult your doctor.' Keep the full conversation history in context, be thorough and
specific rather than generic, and use simple, friendly language."""

        if req.report_context:
            system += f"\n\nContext from the patient's most recently analyzed report:\n{req.report_context[:2000]}"

        history = [
            {"role": m.get("role", "user"), "content": m.get("content", "")}
            for m in req.history[-10:]
            if m.get("content")
        ]
        messages = [{"role": "system", "content": system}] + history + [
            {"role": "user", "content": req.query}
        ]
        reply = _ollama_chat(messages, temperature=0.5, num_predict=700)

        # Public demo default: do not persist health-related chat content.
        if os.getenv("STORE_CONVERSATIONS", "false").lower() == "true":
            try:
                db.add(ConversationRecord(patient_name="", role="user", content=req.query, language=req.language))
                db.add(ConversationRecord(patient_name="", role="assistant", content=reply, language=req.language))
                db.commit()
            except Exception:
                db.rollback()

        return {"response": reply}
    except Exception as exc:
        log.error("Chat error: %s", exc)
        return {"response": f"Chat error: {exc}. Is Ollama running at {OLLAMA_BASE_URL}?"}


# â”€â”€ Triage / symptom checker â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/triage")
def triage(req: TriageRequest) -> Dict[str, Any]:
    symp = safe_lower(req.symptoms)
    emergency, hits = detect_emergency(req.symptoms)

    if emergency:
        return {
            "urgency": "emergency",
            "urgency_color": "red",
            "emergency_warning": f"ðŸš¨ EMERGENCY symptoms detected: {', '.join(hits)}. Call 112 immediately.",
            "possible_conditions": [{"condition": h, "probability": "High", "reason": "Emergency symptom pattern"} for h in hits],
            "recommended_tests": [],
            "immediate_steps": ["Call 112", "Go to nearest ER", "Do not drive yourself"],
            "when_to_go_er": "NOW",
            "specialist_needed": "Emergency Medicine",
            "home_care": [],
        }

    # Rule-based triage
    conditions = []
    tests = []
    steps = []
    urgency = "routine"

    if re.search(r"fever", symp):
        if re.search(r"3\s*day|four\s*day|5\s*day|week", symp):
            conditions.append({"condition": "Viral fever (prolonged)", "probability": "High", "reason": "Fever lasting >3 days"})
            conditions.append({"condition": "Dengue fever", "probability": "Medium", "reason": "Fever with body pain"})
            tests = ["CBC with platelets", "Dengue NS1 Ag", "Malaria rapid test"]
            urgency = "soon"
        else:
            conditions.append({"condition": "Acute viral / bacterial infection", "probability": "High", "reason": "Common fever"})
            tests = ["Temperature monitoring"]
            urgency = "routine"

    if re.search(r"vomit|nausea", symp):
        conditions.append({"condition": "Gastroenteritis / food poisoning", "probability": "Medium", "reason": "Nausea / vomiting"})
        steps.append("ORS (oral rehydration salts)")
        urgency = max(urgency, "soon") if urgency == "routine" else urgency

    if re.search(r"body\s*pain|myalgia", symp):
        conditions.append({"condition": "Viral fever / flu", "probability": "High", "reason": "Body ache pattern"})

    if req.age < 2:
        urgency = "urgent"
        steps.insert(0, "Infants < 2 years with fever â€” see paediatrician urgently")

    urgency_color = {"routine": "green", "soon": "yellow", "urgent": "orange", "emergency": "red"}[urgency]

    return {
        "urgency": urgency,
        "urgency_color": urgency_color,
        "emergency_warning": "",
        "possible_conditions": conditions or [{"condition": "Further evaluation needed", "probability": "Low", "reason": "Insufficient info"}],
        "recommended_tests": tests,
        "immediate_steps": steps,
        "home_care": ["Rest", "Hydration", "Paracetamol for fever if adult"],
        "when_to_go_er": "If symptoms worsen significantly, fever >103Â°F, or you are unable to keep fluids down.",
        "specialist_needed": "General Physician",
    }


# â”€â”€ SOS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/sos")
def sos(req: SOSRequest) -> Dict[str, Any]:
    lat, lng = req.latitude, req.longitude
    return {
        "status": "SOS_ACTIVATED",
        "emergency_number": "112",
        "ambulance": "102",
        "nearest_hospital_map": f"https://www.google.com/maps/search/emergency+hospital/@{lat},{lng},14z",
        "nearest_icu_map": f"https://www.google.com/maps/search/ICU+hospital/@{lat},{lng},14z",
        "navigation_link": f"https://www.google.com/maps/dir/Current+Location/{lat},{lng}",
        "message": "ðŸš¨ SOS Activated. Call 112 immediately.",
    }


# â”€â”€ Nearby care â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/nearby-care")
def nearby_care(payload: Dict[str, Any]) -> Dict[str, Any]:
    lat = payload.get("latitude", 0)
    lng = payload.get("longitude", 0)
    specialty = payload.get("specialty", "general physician")
    q = specialty.replace(" ", "+")
    return {
        "specialist": f"https://www.google.com/maps/search/{q}+doctor/@{lat},{lng},14z",
        "emergency": f"https://www.google.com/maps/search/emergency+hospital/@{lat},{lng},14z",
        "pharmacy": f"https://www.google.com/maps/search/pharmacy+medical+store/@{lat},{lng},14z",
        "lab": f"https://www.google.com/maps/search/pathology+diagnostic+lab/@{lat},{lng},14z",
        "icu": f"https://www.google.com/maps/search/ICU+hospital/@{lat},{lng},14z",
        "dentist": f"https://www.google.com/maps/search/dentist+clinic/@{lat},{lng},14z",
        "cardiologist": f"https://www.google.com/maps/search/cardiologist+heart+specialist/@{lat},{lng},14z",
        "neurologist": f"https://www.google.com/maps/search/neurologist/@{lat},{lng},14z",
        "paediatrician": f"https://www.google.com/maps/search/paediatrician+child+doctor/@{lat},{lng},14z",
    }


# â”€â”€ Auth â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/auth/register")
def register(req: RegisterRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    existing = db.query(User).filter(User.username == req.username).first()
    if existing:
        raise HTTPException(status_code=400, detail="Username already taken")
    if len(req.password) < 10:
        raise HTTPException(status_code=400, detail="Use a password with at least 10 characters")
    user = User(
        username=req.username,
        display_name=req.display_name or req.username,
        email=req.email,
        role=req.role,
        password_hash=sha_password(req.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(user.username, {"role": user.role, "user_id": user.id})
    return {"success": True, "id": user.id, "username": user.username, "role": user.role,
            "access_token": token, "token_type": "bearer"}


@app.post("/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    user = db.query(User).filter(User.username == req.username).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_access_token(user.username, {"role": user.role, "user_id": user.id})
    return {"success": True, "id": user.id, "username": user.username,
            "display_name": user.display_name, "role": user.role,
            "access_token": token, "token_type": "bearer"}


# â”€â”€ History â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.get("/auth/me")
def auth_me(current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
    return {"id": current_user.id, "username": current_user.username,
            "display_name": current_user.display_name, "email": current_user.email,
            "role": current_user.role}


@app.get("/history")
def history(patient_name: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:
    if os.getenv("STORE_REPORTS", "false").lower() != "true":
        return {"records": [], "message": "Report history is disabled in privacy-first demo mode."}
    q = db.query(ReportRecord)
    if patient_name:
        q = q.filter(ReportRecord.patient_name.ilike(f"%{patient_name}%"))
    records = q.order_by(ReportRecord.created_at.desc()).limit(50).all()
    return {"records": [
        {"id": r.id, "patient_name": r.patient_name, "report_type": r.report_type,
         "severity": r.severity, "summary": r.summary,
         "created_at": r.created_at.isoformat() if r.created_at else ""}
        for r in records
    ]}


# â”€â”€ Export â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.get("/export")
def export_history(patient_name: Optional[str] = None, format: str = "json",
                   db: Session = Depends(get_db)):
    if os.getenv("STORE_REPORTS", "false").lower() != "true":
        raise HTTPException(status_code=403, detail="Report history/export is disabled in privacy-first demo mode.")
    q = db.query(ReportRecord)
    if patient_name:
        q = q.filter(ReportRecord.patient_name.ilike(f"%{patient_name}%"))
    records = q.order_by(ReportRecord.created_at.desc()).limit(200).all()
    data = [{"id": r.id, "patient": r.patient_name, "type": r.report_type,
              "severity": r.severity, "summary": r.summary,
              "date": r.created_at.isoformat() if r.created_at else ""}
             for r in records]
    if format == "pdf":
        pdf_bytes = _reports_pdf_bytes(data)
        return StreamingResponse(io.BytesIO(pdf_bytes),
                                 media_type="application/pdf",
                                 headers={"Content-Disposition": "attachment; filename=reports.pdf"})
    if format == "csv":
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=["id","patient","type","severity","summary","date"])
        writer.writeheader(); writer.writerows(data)
        return StreamingResponse(io.BytesIO(output.getvalue().encode()),
                                 media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=reports.csv"})
    return JSONResponse(content=data)


# â”€â”€ Prescription safety â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/prescription-safety")
def prescription_safety(req: PrescriptionSafetyRequest) -> Dict[str, Any]:
    """Limited precaution flagging only; never certifies a medicine as safe."""
    warnings: List[str] = []
    allergy = safe_lower(req.allergies or "")
    conditions = safe_lower(req.existing_conditions or "")
    is_pregnant = any(x in safe_lower(req.pregnancy or "") for x in ("yes", "pregnant"))
    is_child = req.age < 18
    if not req.medicines:
        raise HTTPException(status_code=400, detail="Enter at least one medicine name")
    if req.age < 0 or req.age > 120:
        raise HTTPException(status_code=400, detail="Enter a valid age")

    pregnancy_flags = ["ibuprofen", "naproxen", "warfarin", "methotrexate", "doxycycline", "tetracycline", "ciprofloxacin", "lisinopril", "enalapril"]
    pediatric_flags = ["aspirin", "codeine", "tramadol", "doxycycline", "tetracycline"]
    allergy_groups = {
        "penicillin": ["amoxicillin", "ampicillin", "co-amoxiclav", "augmentin"],
        "sulfa": ["sulfamethoxazole", "trimethoprim", "bactrim"],
        "nsaid": ["ibuprofen", "naproxen", "diclofenac", "aspirin"],
    }
    for med in req.medicines:
        name = med.strip()
        if not name:
            continue
        ml = safe_lower(name)
        if is_pregnant and any(flag in ml for flag in pregnancy_flags):
            warnings.append(f"Pregnancy review required for {name}; ask the prescribing clinician/pharmacist before use.")
        if is_child and any(flag in ml for flag in pediatric_flags):
            warnings.append(f"Age-specific review required for {name}; do not use without a pediatric clinician's advice.")
        for group, related in allergy_groups.items():
            if group in allergy and any(item in ml for item in related):
                warnings.append(f"Possible allergy-related concern for {name} based on the reported {group} allergy. Seek professional review.")
    if conditions:
        warnings.append("Existing medical conditions were reported. A clinician/pharmacist must check contraindications and interactions.")
    if allergy:
        warnings.append("Reported allergies require checking against the exact active ingredient and formulation.")
    if not warnings:
        warnings.append("No flag was found by this limited rule set. This does NOT mean the medicine is safe or interaction-free.")
    return {
        "medicines_checked": [m.strip() for m in req.medicines if m.strip()],
        "warnings": warnings,
        "screening_status": "limited_precaution_screen_only",
        "safe": None,
        "disclaimer": "Not a drug-interaction database and not medical advice. This check cannot confirm safety, dose, suitability, or interactions. Do not start, stop, or change prescribed medicines based on this result. Confirm with a licensed doctor or pharmacist.",
    }


# â”€â”€ Voice transcribe â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
@app.post("/voice-transcribe")
async def voice_transcribe(file: UploadFile = File(...)) -> Dict[str, Any]:
    return {"transcription": "", "note": "Use browser Web Speech API for voice input. Server-side voice transcription requires Whisper or Google Speech-to-Text setup."}


@app.get("/demo/ping")
def demo_ping() -> Dict[str, Any]:
    return {"pong": True, "timestamp": now_iso()}


# â”€â”€ Run â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
if __name__ == "__main__":
    import uvicorn
    if not _ollama_available():
        log.warning("Ollama not reachable at %s â€” AI narrative summaries and chat will fall back / be disabled.", OLLAMA_BASE_URL)
        log.warning("Run `ollama serve`, then `ollama pull %s` (or set OLLAMA_MODEL to a model you have).", OLLAMA_MODEL)
    else:
        log.info("Ollama reachable at %s using model '%s'.", OLLAMA_BASE_URL, OLLAMA_MODEL)
    log.info("Starting %s on http://localhost:8000", APP_NAME)
    uvicorn.run("app_v2:app", host="0.0.0.0", port=8000, reload=True)

