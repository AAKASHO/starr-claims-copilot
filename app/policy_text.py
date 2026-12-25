"""Policy wording lookup: deterministic clause citations from the real policy text."""
import os
import re

BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "policies")
_CACHE = {}


def _load(plan):
    if plan not in _CACHE:
        p = os.path.join(BASE, f"{plan}_policy_wording.txt")
        raw = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
        raw = re.sub(r"\s+", " ", raw)
        # split on clause numbers like "4.2 " that start a clause
        parts = re.split(r"(?<![\d.])(\d\.\d)\s(?=[A-Z])", raw)
        clauses = {}
        for i in range(1, len(parts) - 1, 2):
            clauses[parts[i]] = parts[i + 1].strip()
        _CACHE[plan] = clauses
    return _CACHE[plan]


def cite(plan: str, clause: str) -> dict:
    text = _load(plan).get(clause, "")
    # trim at the next inline clause start so one citation is one clause
    text = re.split(r"\s\d\.\d\s(?=[A-Z])", text)[0]
    return {"plan": plan, "clause": clause, "text": text[:600]}
