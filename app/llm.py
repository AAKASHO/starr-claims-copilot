"""Optional Gemini calls. The system never needs them to produce a number: every payable amount,
decision and fraud flag comes from deterministic code (app/rules.py, app/fraud.py).

LLM roles (all off when GEMINI_API_KEY is unset):
  * transcribe_page: vision fallback for pages OCR could not read (handwriting, bad photos)
  * explain_decision: plain-language summary of an already-computed decision, citing clauses
Data residency: call an India-region endpoint (GEMINI_BASE_URL / Vertex asia-south1) and send only
the page image or the rule trace, never the member's full record.
"""
import base64
import json
import os

import httpx

KEY = os.environ.get("GEMINI_API_KEY", "")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
BASE = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
USAGE = {"calls": 0, "in_tokens": 0, "out_tokens": 0}
# rough INR per 1M tokens for the cost metric (Gemini Flash list price x 85 INR/USD, input/output)
INR_PER_MTOK = (8.5, 34.0)


def enabled() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY", KEY))


def _call(parts: list, json_out=False) -> str:
    key = os.environ.get("GEMINI_API_KEY", KEY)
    body = {"contents": [{"parts": parts}]}
    if json_out:
        body["generationConfig"] = {"responseMimeType": "application/json"}
    r = httpx.post(f"{BASE}/models/{MODEL}:generateContent", params={"key": key}, json=body, timeout=60)
    r.raise_for_status()
    j = r.json()
    um = j.get("usageMetadata", {})
    USAGE["calls"] += 1
    USAGE["in_tokens"] += um.get("promptTokenCount", 0)
    USAGE["out_tokens"] += um.get("candidatesTokenCount", 0)
    return j["candidates"][0]["content"]["parts"][0].get("text", "")


def inr_cost() -> float:
    return round(USAGE["in_tokens"] / 1e6 * INR_PER_MTOK[0] + USAGE["out_tokens"] / 1e6 * INR_PER_MTOK[1], 4)


def transcribe_page(image_path: str) -> str | None:
    """Vision fallback: return the text of a page image, or None when disabled/failed."""
    if not enabled():
        return None
    try:
        mime = "image/png" if image_path.lower().endswith(".png") else "image/jpeg"
        data = base64.b64encode(open(image_path, "rb").read()).decode()
        return _call([{"text": "Transcribe all text on this hospital document exactly, preserving line "
                               "structure and numbers. Output plain text only."},
                      {"inline_data": {"mime_type": mime, "data": data}}])
    except Exception:
        return None


def explain_decision(trace: dict, clauses: list[dict]) -> str | None:
    """Explain an ALREADY computed decision in 3-4 sentences, citing clause numbers from `clauses`.
    The model cannot change any number: it receives the final numbers as facts."""
    if not enabled():
        return None
    try:
        prompt = ("You are a claims officer's assistant. Using ONLY the policy clauses and the computed "
                  "figures below, explain in 3-4 plain sentences why the claim was paid this way. Cite "
                  "clause numbers like (clause 4.2). Do not recompute or change any amount.\n"
                  f"FIGURES: {json.dumps(trace, default=str)}\nCLAUSES: {json.dumps(clauses)}")
        return _call([{"text": prompt}]).strip()
    except Exception:
        return None
