"""OCR layer: pdftoppm + tesseract, with an on-disk cache keyed by file hash.
Returns one text per page so every extracted field can point at its source page."""
import hashlib
import os
import subprocess
import tempfile
import glob

from . import llm

# A page with fewer letters/digits than this counts as unreadable by Tesseract.
MIN_CHARS = 40
CACHE = os.environ.get("OCR_CACHE_DIR", "/tmp/ocr_cache")


def _tess(png: str, psm: int = 6) -> str:
    r = subprocess.run(["tesseract", png, "-", "--psm", str(psm)], capture_output=True, text=True, timeout=120)
    return r.stdout


def _read(image: str, psm: int) -> str:
    """Tesseract first; only an unreadable page goes to the optional vision fallback
    (which does nothing unless GEMINI_API_KEY is set)."""
    text = _tess(image, psm)
    if sum(c.isalnum() for c in text) < MIN_CHARS:
        text = llm.transcribe_page(image) or text
    return text


def ocr_file(path: str, dpi: int = 200, psm: int = 6) -> list[str]:
    """Return list of page texts for a PDF or image file.
    dpi/psm let the pipeline retry a page with a sharper setting when a bill's
    arithmetic does not reconcile (see pipeline.process_files)."""
    h = hashlib.sha256(open(path, "rb").read()).hexdigest()
    os.makedirs(CACHE, exist_ok=True)
    cf = os.path.join(CACHE, f"{h}_{dpi}_{psm}.txt")
    if os.path.exists(cf):
        return open(cf, encoding="utf-8").read().split("\n\f\n")
    if path.lower().endswith(".pdf"):
        with tempfile.TemporaryDirectory() as t:
            subprocess.run(["pdftoppm", "-r", str(dpi), "-png", path, os.path.join(t, "p")], check=True, timeout=120)
            pages = [_read(p, psm) for p in sorted(glob.glob(os.path.join(t, "p*.png")))]
    else:
        pages = [_read(path, psm)]
    open(cf, "w", encoding="utf-8").write("\n\f\n".join(pages))
    return pages
