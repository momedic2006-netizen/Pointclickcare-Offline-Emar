#!/usr/bin/env python3
"""Convert scanned or text MAR / resident-profile PDFs into searchable PDFs and eMAR JSON.

Offline helper for the local eMAR downtime app. Uses Poppler (pdftotext, pdftoppm)
and Tesseract, or ocrmypdf when it is installed. No network access is required.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

MIN_TEXT_CHARS = 40


def which(name: str) -> str | None:
    return shutil.which(name)


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def printable_text(text: str) -> str:
    return "".join(ch for ch in text if ch.isprintable() and not ch.isspace())


def pdf_text(path: Path) -> str:
    if not which("pdftotext"):
        return ""
    proc = run(["pdftotext", "-layout", str(path), "-"], check=False)
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", errors="replace")


def is_scanned(path: Path) -> bool:
    return len(printable_text(pdf_text(path))) < MIN_TEXT_CHARS


def check_deps() -> int:
    tools = {
        "pdftotext": which("pdftotext"),
        "pdftoppm": which("pdftoppm"),
        "tesseract": which("tesseract"),
        "pdfunite": which("pdfunite"),
        "ocrmypdf": which("ocrmypdf"),
    }
    print("Dependency check")
    for name, path in tools.items():
        status = path if path else "not found"
        optional = " (optional)" if name in {"pdfunite", "ocrmypdf"} else ""
        print(f"  {name}: {status}{optional}")
    missing = [name for name in ("pdftotext", "pdftoppm", "tesseract") if not tools[name]]
    if missing:
        print("Missing required tools: " + ", ".join(missing))
        return 1
    print("Required OCR tools are available.")
    return 0


def ocr_page_image(image: Path, out_base: Path, psm: str = "4") -> Path:
    run(["tesseract", str(image), str(out_base), "--psm", psm, "pdf"])
    return Path(str(out_base) + ".pdf")


def make_searchable_pdf(src: Path, dest: Path) -> str:
    """Return the method used: text-copy, ocrmypdf, or tesseract."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not is_scanned(src):
        shutil.copyfile(src, dest)
        return "text-copy"
    if which("ocrmypdf"):
        proc = run(["ocrmypdf", "--force-ocr", "--output-type", "pdf", str(src), str(dest)], check=False)
        if proc.returncode == 0 and dest.exists():
            return "ocrmypdf"
    if not which("pdftoppm") or not which("tesseract"):
        raise RuntimeError("Scanned PDF needs pdftoppm and tesseract, or ocrmypdf.")
    with tempfile.TemporaryDirectory(prefix="emar-ocr-") as tmp:
        tmp_path = Path(tmp)
        prefix = tmp_path / "page"
        run(["pdftoppm", "-png", "-r", "200", str(src), str(prefix)])
        pages = sorted(tmp_path.glob("page*.png"))
        if not pages:
            raise RuntimeError("pdftoppm produced no page images.")
        pdfs = []
        for i, page in enumerate(pages, start=1):
            pdfs.append(ocr_page_image(page, tmp_path / f"ocr-{i:03d}", "4"))
        if len(pdfs) == 1:
            shutil.copyfile(pdfs[0], dest)
        elif which("pdfunite"):
            run(["pdfunite", *[str(p) for p in pdfs], str(dest)])
        else:
            shutil.copyfile(pdfs[0], dest)
    return "tesseract"


def norm_date(value: str) -> str:
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", value or "")
    if not m:
        return ""
    return f"{int(m.group(3)):04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"


def slug(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return s or "item"


CODE_STATUS = {
    "G": "Given",
    "H": "Held",
    "R": "Refused",
    "LWM": "left_with_meds",
    "LWO": "left_without_meds",
}


def parse_signoff(blob: str) -> dict | None:
    text = blob.replace("|", " ")
    m = re.search(
        r"\b(LWM|LWO|G|H|R)\s*([A-Z]{2})\b(?:\s+(\d{1,2}:\d{2}))?",
        text,
    )
    if not m:
        m = re.search(r"\b(G|H|R)([A-Z]{2})\b(?:\s+(\d{1,2}:\d{2}))?", text)
    if not m:
        return None
    code = m.group(1)
    initials = m.group(2)
    actual = m.group(3) or ""
    return {"code": code, "status": CODE_STATUS.get(code, "Given"), "initials": initials, "actualTime": actual}


def looks_like_order_title(line: str) -> bool:
    s = line.strip()
    if not s or len(s) < 6:
        return False
    if re.match(r"^(give|check|as needed|chart codes|staff:|emergency|primary|resident:|room:|allergies:|period:|order\b|medication administration|fictional)", s, re.I):
        return False
    return bool(re.search(r"\b(tablet|capsule|mg|mcg|solution|cream|weight|glucose|check|reminder)\b", s, re.I))


def parse_mar_text(text: str) -> dict:
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    resident = {
        "id": "",
        "sourceId": "",
        "name": "",
        "room": "",
        "unit": "",
        "dob": "",
        "allergies": "",
        "codeStatus": "",
        "notes": "",
        "meds": [],
        "profile": {
            "admissionDate": "",
            "contacts": [],
            "providers": [],
            "pharmacies": [],
            "hospitals": [],
            "funeralHomes": [],
            "diagnoses": [],
            "residentNo": "",
            "importedAt": datetime.now().isoformat(timespec="seconds"),
        },
    }
    for ln in lines:
        m = re.search(r"Resident:\s*(.+?)(?:\s*\(([^)]+)\))?\s*$", ln, re.I)
        if m and not resident["name"]:
            resident["name"] = m.group(1).strip()
            if m.group(2):
                resident["sourceId"] = m.group(2).strip()
                resident["profile"]["residentNo"] = resident["sourceId"]
        m = re.search(r"Room:\s*([0-9]+\s*[A-Za-z0-9]*)", ln, re.I)
        if m and not resident["room"]:
            resident["room"] = re.sub(r"\s+", "", m.group(1)).strip()
        m = re.search(r"Unit:\s*([A-Za-z][A-Za-z ]+?)(?:\s+DOB:|$)", ln, re.I)
        if m and not resident["unit"]:
            resident["unit"] = m.group(1).strip()
        m = re.search(r"DOB:\s*(\d{1,2}/\d{1,2}/\d{4})", ln, re.I)
        if m and not resident["dob"]:
            resident["dob"] = m.group(1)
        m = re.search(r"Allergies:\s*(.+?)(?:\s+Code Status:|$)", ln, re.I)
        if m and not resident["allergies"]:
            resident["allergies"] = m.group(1).strip()
        m = re.search(r"Code Status:\s*([A-Za-z]+)", ln, re.I)
        if m and not resident["codeStatus"]:
            resident["codeStatus"] = m.group(1).strip().upper()
        m = re.search(r"Emergency Contact:\s*(.+)", ln, re.I)
        if m:
            rest = m.group(1).strip()
            phone = ""
            pm = re.search(r"(\d{3}-\d{4}|\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4})", rest)
            if pm:
                phone = pm.group(1)
                rest = rest.replace(phone, " ").strip()
            parts = rest.split()
            relationship = parts[-1] if len(parts) > 1 else ""
            name = " ".join(parts[:-1]) if len(parts) > 1 else rest
            resident["profile"]["contacts"].append({
                "name": name.strip(),
                "types": ["Emergency Contact #1"],
                "relationship": relationship,
                "phones": [phone] if phone else [],
            })
        m = re.search(r"Primary Physician:\s*(.+)", ln, re.I)
        if m:
            rest = m.group(1).strip()
            phone = ""
            pm = re.search(r"(\d{3}-\d{4}|\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4})", rest)
            if pm:
                phone = pm.group(1)
                rest = rest.replace(phone, " ").strip()
            resident["profile"]["providers"].append({
                "role": "Primary Physician",
                "name": rest.strip(" ,"),
                "phone": phone,
                "fax": "",
                "primary": True,
            })

    # Profile face-sheet style labels
    for i, ln in enumerate(lines):
        if re.search(r"RESIDENT INFORMATION", ln, re.I) and not resident["name"]:
            pass

    orders = []
    current = None
    stop = False
    for ln in lines:
        if re.match(r"^Chart Codes:", ln, re.I):
            stop = True
        if stop:
            continue
        if looks_like_order_title(ln):
            if current:
                orders.append(current)
            current = {"title": ln, "lines": [ln]}
        elif current:
            current["lines"].append(ln)
    if current:
        orders.append(current)

    meds = []
    administrations = []
    rid = "res_" + slug(resident["name"] or "unknown")
    resident["id"] = rid
    for idx, order in enumerate(orders, start=1):
        blob = " ".join(order["lines"])
        title = order["title"]
        title = re.sub(r"\s+\d{1,2}:\d{2}\b.*$", "", title).strip()
        prn = bool(re.search(r"\bPRN\b", blob))
        times = []
        if not prn:
            for tm in re.findall(r"\b(\d{1,2}:\d{2})\b", blob):
                # skip actual administration clock if it is attached to initials later; keep scheduled times
                if tm not in times:
                    times.append(tm)
        sign = parse_signoff(blob)
        if sign and sign["actualTime"] and sign["actualTime"] in times and prn:
            times = [t for t in times if t != sign["actualTime"]]
        if sign and sign["actualTime"] and not prn:
            # actual time is not a scheduled time when it differs; keep scheduled times only
            pass
        directions = []
        for ln in order["lines"][1:]:
            cleaned = re.sub(r"\b\d{1,2}/\d{1,2}/\d{4}\b", " ", ln)
            cleaned = re.sub(r"\|", " ", cleaned)
            cleaned = re.sub(r"\b(LWM|LWO|G|H|R)\s*[A-Z]{2}\b(?:\s+\d{1,2}:\d{2})?", " ", cleaned)
            cleaned = re.sub(r"\b(G|H|R)[A-Z]{2}\b", " ", cleaned)
            cleaned = re.sub(r"\b\d{1,2}:\d{2}\b", " ", cleaned)
            cleaned = re.sub(r"\bPRN\b", " ", cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
            if cleaned:
                directions.append(cleaned)
        instructions = " ".join(directions).strip()
        kind = "task" if re.search(r"\b(weight|glucose|safety|bathroom)\b", title, re.I) and not re.search(r"\b(tablet|capsule|mg)\b", title, re.I) else "medication"
        vitals = []
        low = (title + " " + instructions).lower()
        if "blood pressure" in low or re.search(r"\bbp\b", low):
            vitals.append("BP")
        if "heart rate" in low or re.search(r"\bhr\b", low):
            vitals.append("HR")
        if "pain" in low:
            vitals.append("Pain")
        if "weight" in low:
            vitals.append("Weight")
        if "glucose" in low:
            vitals.append("BG")
        route = "PO" if re.search(r"\b(by mouth|oral|tablet|capsule)\b", low) else ""
        dose = "Give 1 tablet" if re.search(r"tablet", low) else ""
        med_id = "med_" + slug(title)[:40] + f"_{idx}"
        med = {
            "id": med_id,
            "name": title,
            "dose": dose,
            "route": route,
            "times": [] if prn else times,
            "type": "prn" if prn else "scheduled",
            "kind": kind,
            "instructions": instructions,
            "vitalsPrompts": vitals,
            "scheduleMode": "prn" if prn else "daily",
            "daysOfWeek": [] if prn else [0, 1, 2, 3, 4, 5, 6],
            "intervalDays": None,
            "anchorDate": None,
            "discontinuedAt": None,
            "holds": [],
            "active": True,
            "endedOnPrintedMar": False,
        }
        interval = re.search(r"every\s+(\d+)\s+hours", instructions, re.I)
        if interval:
            med["minIntervalHours"] = int(interval.group(1))
        meds.append(med)
        if sign:
            date_m = re.search(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", blob)
            admin_date = norm_date(date_m.group(1)) if date_m else ""
            scheduled_time = "PRN" if prn else (times[0] if times else "")
            actual = sign["actualTime"] or (scheduled_time if scheduled_time != "PRN" else "")
            administrations.append({
                "id": f"adm_{idx}",
                "residentId": rid,
                "medId": med_id,
                "scheduledDate": admin_date,
                "scheduledTime": scheduled_time,
                "status": "PRN Given" if prn and sign["status"] == "Given" else sign["status"],
                "adminDate": admin_date,
                "adminTime": actual,
                "nurseInitials": sign["initials"],
                "nurseName": "",
                "vitals": {},
                "notes": f"Imported sign-off code {sign['code']}",
                "createdAt": datetime.now().isoformat(timespec="seconds"),
                "updatedAt": datetime.now().isoformat(timespec="seconds"),
                "audit": [],
                "source": "pdf-ocr",
            })
    resident["meds"] = meds
    return {
        "app": "local-emar",
        "version": 1,
        "exportedAt": datetime.now().isoformat(timespec="seconds"),
        "source": "pdf-ocr",
        "settings": {"dueBeforeMinutes": 60, "lateAfterMinutes": 60, "audioEnabled": False},
        "activeNurse": {"name": "", "initials": ""},
        "residents": [resident] if resident["name"] or meds else [],
        "administrations": administrations,
        "vitalsLogs": [],
        "lastBackupAt": None,
    }


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def collect_inputs(paths: list[Path]) -> list[Path]:
    found = []
    for path in paths:
        if path.is_dir():
            found.extend(sorted(path.glob("*.pdf")))
            found.extend(sorted(path.glob("*.zip")))
        elif path.suffix.lower() in {".pdf", ".zip"}:
            found.append(path)
    return found


def pdfs_from_zip(path: Path, tmp: Path) -> list[Path]:
    out = []
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.lower().endswith(".pdf") and not name.endswith("/"):
                target = tmp / Path(name).name
                target.write_bytes(zf.read(name))
                out.append(target)
    return out


def process_pdf(src: Path, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    scanned = is_scanned(src)
    searchable = out_dir / (src.stem + "-searchable.pdf")
    method = make_searchable_pdf(src, searchable)
    text = pdf_text(searchable)
    parsed = parse_mar_text(text)
    json_path = out_dir / (src.stem + "-emar.json")
    atomic_write(json_path, json.dumps(parsed, indent=2).encode("utf-8"))
    text_path = out_dir / (src.stem + "-ocr.txt")
    atomic_write(text_path, text.encode("utf-8"))
    return {
        "source": str(src),
        "scanned": scanned,
        "method": method,
        "searchablePdf": str(searchable),
        "json": str(json_path),
        "text": str(text_path),
        "residents": len(parsed["residents"]),
        "orders": sum(len(r.get("meds") or []) for r in parsed["residents"]),
        "signoffs": len(parsed["administrations"]),
        "parsed": parsed,
    }


def demo_test(sample: Path, out_dir: Path) -> int:
    before = printable_text(pdf_text(sample))
    print(f"Before OCR printable characters: {len(before)}")
    result = process_pdf(sample, out_dir)
    after_text = pdf_text(Path(result["searchablePdf"]))
    print(f"Detected scanned/image-only: {result['scanned']}")
    print(f"OCR method: {result['method']}")
    print(f"Searchable PDF: {result['searchablePdf']}")
    print(f"Parsed JSON: {result['json']}")
    checks = {
        "Doe, John": "Doe, John" in after_text,
        "Lisinopril": "Lisinopril" in after_text,
        "Metoprolol": "Metoprolol" in after_text,
        "Acetaminophen": "Acetaminophen" in after_text,
        "Trazodone": "Trazodone" in after_text,
        "08:00": "08:00" in after_text,
        "12:00": "12:00" in after_text,
        "20:00": "20:00" in after_text,
        "JD": "JD" in after_text,
        "MK": "MK" in after_text,
    }
    for label, ok in checks.items():
        print(f"  searchable text contains {label}: {ok}")
    parsed = result["parsed"]
    resident = parsed["residents"][0] if parsed["residents"] else {}
    print(f"Resident: {resident.get('name')} room {resident.get('room')} unit {resident.get('unit')}")
    print(f"Orders: {len(resident.get('meds') or [])}")
    for med in resident.get("meds") or []:
        print(f"  - {med['name']} | {med['type']} | times {med['times']}")
    print(f"Sign-offs: {len(parsed['administrations'])}")
    for adm in parsed["administrations"]:
        print(f"  - {adm['scheduledDate']} {adm['scheduledTime']} {adm['status']} {adm['nurseInitials']} actual {adm['adminTime']}")
    ok = len(before) == 0 and result["scanned"] and all(checks.values()) and resident.get("name") == "Doe, John" and len(resident.get("meds") or []) == 4 and len(parsed["administrations"]) == 4
    print("DEMO TEST " + ("PASSED" if ok else "FAILED"))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="OCR scanned MAR/profile PDFs and parse them into local eMAR JSON.")
    parser.add_argument("inputs", nargs="*", help="PDF, ZIP, or folder")
    parser.add_argument("--out-dir", default="ocr-output", help="Output folder")
    parser.add_argument("--check-deps", action="store_true")
    parser.add_argument("--demo-test", action="store_true")
    args = parser.parse_args()
    if args.check_deps:
        return check_deps()
    here = Path(__file__).resolve().parent
    if args.demo_test:
        sample = here / "samples" / "sample-scanned-admin-sheet.pdf"
        out_dir = Path(args.out_dir) if args.out_dir != "ocr-output" else here / "samples" / "ocr-output"
        return demo_test(sample, out_dir)
    inputs = collect_inputs([Path(p) for p in args.inputs])
    if not inputs:
        parser.error("Provide a PDF, ZIP, or folder of PDFs.")
    out_dir = Path(args.out_dir)
    with tempfile.TemporaryDirectory(prefix="emar-zip-") as tmp:
        pdfs = []
        for item in inputs:
            if item.suffix.lower() == ".zip":
                pdfs.extend(pdfs_from_zip(item, Path(tmp)))
            else:
                pdfs.append(item)
        for pdf in pdfs:
            result = process_pdf(pdf, out_dir)
            print(json.dumps({k: v for k, v in result.items() if k != "parsed"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
