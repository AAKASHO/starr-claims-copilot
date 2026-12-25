"""Page classification and structured extraction from OCR text.

Deterministic regex/fuzzy parsing is the primary path (cheap, auditable, runs
offline). An optional vision-LLM pass (app/llm.py) fills gaps when OCR output is
too poor to parse. Every extracted value keeps a reference to its source page.
"""
import re
import difflib
from datetime import date, datetime

CANON = [  # (canonical key, keywords) -- longest/most specific first
    ("diet_attendant", ["diet charges for attendant", "diet charges"]),
    ("room_rent", ["room rent"]),
    ("nursing", ["nursing charges", "nursing"]),
    ("doctor_visit", ["doctor visit charges", "doctor visit"]),
    ("surgeon", ["surgeon fees", "surgeon"]),
    ("anaesthetist", ["anaesthetist fees", "anaesthetist"]),
    ("ot", ["ot charges"]),
    ("implants", ["implants"]),
    ("pharmacy", ["pharmacy"]),
    ("diagnostics", ["diagnostics"]),
    ("consumables", ["consumables"]),
    ("admission_kit", ["admission kit"]),
    ("toiletries", ["toiletries"]),
    ("attendant", ["attendant charges"]),
    ("documentation", ["documentation charges"]),
    ("gloves", ["gloves"]),
    ("telephone", ["telephone charges"]),
    ("cosmetic", ["cosmetic charges"]),
]
ALL_KW = [(k, kw) for k, kws in CANON for kw in kws]

MONEY = re.compile(r"(\d[\d,]*(?:\.\d{1,2})?)\s*$")


def clean_line(line: str) -> str:
    """Repair common OCR damage: '107, 800.00', '600. 00', trailing smudges."""
    line = re.sub(r"(?<=\d)\s*,\s*(?=\d)", ",", line)
    line = re.sub(r"(?<=\d)\.\s+(?=\d\d\b)", ".", line)
    line = re.sub(r"[^\w]+$", "", line)
    return line.strip(" |:;_~'\"")


def clean_name(s):
    if not s:
        return s
    s = re.sub(r"[^A-Za-z.' ]", " ", s)
    s = re.sub(r"^(?:[A-Za-z]\s)+", "", s)  # stray single letters from smudges
    return re.sub(r"\s+", " ", s).strip()
DATE = re.compile(r"(20\d\d)[-/.](\d\d)[-/.](\d\d)")


def classify_page(text: str) -> str:
    t = text.lower()
    if "final bill" in t or "invoice" in t or ("particulars" in t and "total" in t):
        return "bill"
    if "discharge summary" in t or "date of discharge" in t:
        return "discharge"
    if "starr health insurance" in t or ("member:" in t and "sum insured" in t):
        return "id"
    if any(w in t for w in ("haemoglobin", "platelets", "creatinine", "diagnostics lab", "collected")):
        return "lab"
    if re.search(r"\brx\b", t) or "mbbs" in t:
        return "prescription"
    return "other"


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _rupees(s: str) -> float:
    """Bills are in whole rupees; a non-zero 'paise' part is OCR noise (400.90 for 400.00)."""
    return float(int(_num(s)))


def _d(m):
    try:
        return date(int(m[0]), int(m[1]), int(m[2]))
    except Exception:
        return None


def _find_date(text: str, label_pat: str):
    m = re.search(label_pat + r"[^\n]*?" + DATE.pattern, text, re.I)
    if not m:
        return None
    return _d(m.groups()[-3:])


def match_label(label: str):
    l = re.sub(r"[^a-z ]", "", label.lower()).strip()
    if not l:
        return None
    for k, kw in ALL_KW:
        if kw in l:
            return k
    best, bs = None, 0.0
    for k, kw in ALL_KW:
        s = difflib.SequenceMatcher(None, l, kw).ratio()
        if s > bs:
            best, bs = k, s
    return best if bs >= 0.78 else None


def parse_bill(text: str) -> dict:
    out = {"items": [], "printed_total": None, "unmatched": []}
    for line in text.splitlines():
        line = clean_line(line)
        if not line:
            continue
        mt = re.match(r"(?i)total\s*[:\-]?\s*(?:rs\.?)?\s*([\d,]+(?:\.\d+)?)", line)
        if mt:
            out["printed_total"] = _rupees(mt.group(1))
            continue
        m = MONEY.search(line)
        if not m or "." not in m.group(1):
            continue
        label = line[: m.start()].strip(" .:|_-")
        if re.search(r"(?i)bill no|gstin|policy no|phone no|room:", label):
            continue
        key = match_label(label)
        if key:
            out["items"].append({"key": key, "label": label, "amount": _rupees(m.group(1))})
        elif label:
            out["unmatched"].append(line)
    out["lines_sum"] = round(sum(i["amount"] for i in out["items"]), 2)
    m = re.search(r"Patient[ \t]*[:;\-][ \t]*([^\n]+)", text)
    out["patient"] = clean_name(m.group(1)) if m else None
    out["bill_no"] = (re.search(r"Bill No\s*[:\-]?\s*([A-Z0-9/\-]+)", text) or [None, None])[1]
    out["bill_date"] = _find_date(text, r"Bill Date")
    out["admitted"] = _find_date(text, r"Admitted")
    out["discharged"] = _find_date(text, r"Discharged")
    m = re.search(r"Policy No\s*[:\-]?\s*([A-Z0-9$]{8,12})", text)
    out["policy_no"] = _fix_policy(m.group(1)) if m else None
    m = re.search(r"Age\s*/\s*Sex\s*[:\-]?\s*(\d{1,3})\s*/\s*[MFmf]\b", text)
    out["age"] = int(m.group(1)) if m else None
    m = re.search(r"Room:\s*(ICU|[A-Za-z ]+?room)\s*@\s*Rs\.?\s*([\d,]+)/?day\s*[x×]\s*(\d+)", text, re.I)
    if m:
        out["room_type"] = "icu" if m.group(1).lower().startswith("icu") else "normal"
        out["room_rate"] = _num(m.group(2))
        out["room_days"] = int(m.group(3))
    hm = re.search(r"^(.+?)\n", text.strip())
    out["hospital"] = hm.group(1).strip(" |_") if hm else None
    return out


def _fix_policy(s: str) -> str:
    s = s.replace("$", "S")
    if s.startswith("TH"):
        s = "S" + s
    return s


def parse_discharge(text: str) -> dict:
    out = {}
    m = re.search(r"Name[ \t]*[:;\-][ \t]*([^\n]+)", text)
    out["patient"] = clean_name(m.group(1)) if m else None
    out["admission"] = _find_date(text, r"Date of admission")
    out["discharge"] = _find_date(text, r"Date of discharge")
    m = re.search(r"Diagnosis\s*[:;\-]\s*([^\n]+)", text)
    if m:
        d = re.sub(r"\(.*$", "", m.group(1))
        out["diagnosis"] = re.sub(r"[^A-Za-z ]", "", d).strip()
    m = re.search(r"Procedure\s*[:;\-]\s*([^\n]+)", text)
    out["procedure"] = re.sub(r"[^A-Za-z ]", "", m.group(1)).strip() if m else None
    m = re.search(r"Age\s*[:\-]\s*(\d{1,3})", text)
    out["age"] = int(m.group(1)) if m else None
    out["day_care_text"] = bool(re.search(r"day[\s\-]?care", text, re.I))
    return out


def parse_id(text: str) -> dict:
    out = {}
    m = re.search(r"Member[ \t]*[:;\-][ \t]*([^\n]+)", text)
    out["member"] = clean_name(m.group(1)) if m else None
    m = re.search(r"Policy No\s*[:\-]?\s*([A-Z0-9$]{8,12})", text)
    out["policy_no"] = _fix_policy(m.group(1)) if m else None
    m = re.search(r"Plan\s*[:\-]\s*Starr\s+(\w+)", text, re.I)
    out["plan"] = m.group(1).lower() if m else None
    out["dob"] = _find_date(text, r"DOB")
    m = re.search(r"Sum insured\s*[:\-]\s*Rs\s*([\d,]+)", text, re.I)
    out["sum_insured"] = _num(m.group(1)) if m else None
    return out


def parse_rx(text: str) -> dict:
    m = re.search(r"Name[ \t]*[:;\-][ \t]*([^\n]+)", text)
    return {"patient": clean_name(m.group(1)) if m else None}


def parse_lab(text: str) -> dict:
    m = re.search(r"Patient\s*[:;\-]\s*([^\n|]+?)\s*(?:\||Collected|$)", text, re.M)
    return {"patient": clean_name(m.group(1)) if m else None, "collected": _find_date(text, r"Collected")}


def name_sim(a, b) -> float:
    if not a or not b:
        return 1.0
    a = re.sub(r"[^a-z ]", "", a.lower()).strip()
    b = re.sub(r"[^a-z ]", "", b.lower()).strip()
    return difflib.SequenceMatcher(None, a, b).ratio()


def extract_claim(pages: list[dict]) -> dict:
    """pages: [{file, page, text}] -> structured claim extraction with sources."""
    docs = {"bill": [], "discharge": [], "id": [], "prescription": [], "lab": [], "other": []}
    for p in pages:
        p["type"] = classify_page(p["text"])
        parsed = {}
        if p["type"] == "bill":
            parsed = parse_bill(p["text"])
        elif p["type"] == "discharge":
            parsed = parse_discharge(p["text"])
        elif p["type"] == "id":
            parsed = parse_id(p["text"])
        elif p["type"] == "prescription":
            parsed = parse_rx(p["text"])
        elif p["type"] == "lab":
            parsed = parse_lab(p["text"])
        p["parsed"] = parsed
        docs[p["type"]].append(p)

    def first(kind, key):
        for p in docs[kind]:
            v = p["parsed"].get(key)
            if v not in (None, "", []):
                return v, p
        return None, None

    f = {}
    src = {}
    def put(name, val, page):
        f[name] = val
        src[name] = {"file": page["file"], "page": page["page"]} if page else None

    # prefer the discharge summary for clinical fields, bill for money
    v, p = first("discharge", "patient")
    if not v:
        v, p = first("bill", "patient")
    put("patient_name", v, p)
    v, p = first("discharge", "admission")
    if not v:
        v, p = first("bill", "admitted")
    put("admission_date", v, p)
    v, p = first("discharge", "discharge")
    if not v:
        v, p = first("bill", "discharged")
    put("discharge_date", v, p)
    v, p = first("discharge", "diagnosis")
    put("diagnosis", v, p)
    v, p = first("discharge", "procedure")
    put("procedure", v, p)
    # primary bill = bill with the most line items
    bills = sorted(docs["bill"], key=lambda b: -len(b["parsed"].get("items", [])))
    bill = bills[0] if bills else None
    put("total_billed", bill["parsed"].get("printed_total") if bill else None, bill)
    f["items"] = bill["parsed"].get("items", []) if bill else []
    src["items"] = {"file": bill["file"], "page": bill["page"]} if bill else None
    for k in ("room_type", "room_rate", "room_days", "lines_sum", "bill_no", "age", "hospital"):
        f["bill_" + k] = bill["parsed"].get(k) if bill else None
    idv, idp = first("id", "plan")
    f["plan"] = idv
    f["id_dob"], _ = first("id", "dob")
    f["id_sum_insured"], _ = first("id", "sum_insured")
    f["id_member"], _ = first("id", "member")
    f["id_policy_no"], _ = first("id", "policy_no")
    f["discharge_age"], _ = first("discharge", "age")
    f["day_care_text"] = any(p["parsed"].get("day_care_text") for p in docs["discharge"])
    f["bill_policy_no"] = bill["parsed"].get("policy_no") if bill else None
    f["names"] = {
        "discharge": first("discharge", "patient")[0],
        "bill": first("bill", "patient")[0],
        "id": first("id", "member")[0],
        "prescription": first("prescription", "patient")[0],
        "lab": first("lab", "patient")[0],
    }
    f["bills"] = [
        {"bill_no": b["parsed"].get("bill_no"), "total": b["parsed"].get("printed_total"),
         "lines_sum": b["parsed"].get("lines_sum"), "file": b["file"], "page": b["page"],
         "patient": b["parsed"].get("patient"), "date": str(b["parsed"].get("bill_date") or "")}
        for b in docs["bill"]
    ]
    return {"fields": f, "sources": src, "pages": [
        {"file": p["file"], "page": p["page"], "type": p["type"]} for p in pages]}
