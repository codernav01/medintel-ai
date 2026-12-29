"""Idempotent release cleanup for the hosted-demo archive."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "frontend" / "MedIntel_AI_Enterprise_Pro.html"
BACKEND = ROOT / "backend" / "app_v2.py"


def remove_duplicate_block(text: str, marker: str, end_marker: str) -> str:
    first = text.find(marker)
    second = text.find(marker, first + len(marker)) if first >= 0 else -1
    if second < 0:
        return text
    end = text.find(end_marker, second)
    if end < 0:
        raise RuntimeError(f"Could not find end marker: {marker}")
    return text[:second] + text[end:]


def main() -> None:
    if HTML.exists():
        html = HTML.read_text(encoding="utf-8")
        tab = '    <button class="tab-btn" data-tab="medicineSection" onclick="openTab(this)">Medicine Precautions</button>\n'
        html = html.replace(tab + tab, tab)
        html = remove_duplicate_block(html, '  <section id="medicineSection" class="section">', '  <section id="careSection"')
        html = remove_duplicate_block(html, 'async function checkMedicinePrecautions() {', 'function applyScale() {')
        HTML.write_text(html, encoding="utf-8")

    if BACKEND.exists():
        source = BACKEND.read_text(encoding="utf-8")
        duplicate = '    if len(req.password) < 10:\n        raise HTTPException(status_code=400, detail="Use a password with at least 10 characters")\n    if len(req.password) < 10:\n        raise HTTPException(status_code=400, detail="Use a password with at least 10 characters")\n'
        source = source.replace(duplicate, '    if len(req.password) < 10:\n        raise HTTPException(status_code=400, detail="Use a password with at least 10 characters")\n')
        source = source.replace(
            '    try:\n        extracted_text, raw_bytes = _read_text_from_file(file)\n    except Exception as exc:\n        log.error("File read failed: %s", exc)\n\n    if len(raw_bytes) > int(os.getenv("MAX_UPLOAD_MB", "15")) * 1024 * 1024:\n        raise HTTPException(status_code=413, detail="File is too large. Maximum upload size is 15 MB.")\n',
            '    try:\n        extracted_text, raw_bytes = _read_text_from_file(file)\n    except Exception as exc:\n        log.error("File read failed: %s", exc)\n        raise HTTPException(status_code=400, detail="The uploaded document could not be read")\n\n    max_upload_mb = int(os.getenv("MAX_UPLOAD_MB", "15"))\n    if len(raw_bytes) > max_upload_mb * 1024 * 1024:\n        raise HTTPException(status_code=413, detail=f"File is too large. Maximum upload size is {max_upload_mb} MB.")\n'
        )
        source = source.replace(
            'def history(patient_name: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:\n    q = db.query(ReportRecord)\n',
            'def history(patient_name: Optional[str] = None, db: Session = Depends(get_db)) -> Dict[str, Any]:\n    if os.getenv("STORE_REPORTS", "false").lower() != "true":\n        return {"records": [], "message": "Report history is disabled in privacy-first demo mode."}\n    q = db.query(ReportRecord)\n'
        )
        source = source.replace(
            'def export_history(patient_name: Optional[str] = None, format: str = "json",\n                   db: Session = Depends(get_db)):\n    q = db.query(ReportRecord)\n',
            'def export_history(patient_name: Optional[str] = None, format: str = "json",\n                   db: Session = Depends(get_db)):\n    if os.getenv("STORE_REPORTS", "false").lower() != "true":\n        raise HTTPException(status_code=403, detail="Report history/export is disabled in privacy-first demo mode.")\n    q = db.query(ReportRecord)\n'
        )
        BACKEND.write_text(source, encoding="utf-8")

    init = ROOT / "backend" / "__init__.py"
    if init.exists():
        init.write_text('"""MedIntel AI FastAPI backend package."""\n', encoding="utf-8")

    print("Release cleanup complete.")


if __name__ == "__main__":
    main()
