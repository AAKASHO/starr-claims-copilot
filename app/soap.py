"""SOAP 1.1 adapter for the legacy Starr core system.

Handles: session lifecycle (login, 5 min / 25 call expiry, re-login on SESSION_EXPIRED),
retries with backoff on SYSTEM_BUSY / network errors, and idempotent decision pushes via
a deterministic RequestId (same claim + same decision => same RequestId => core returns
the first result instead of creating a duplicate submission).
"""
import hashlib
import os
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date

import httpx

NS = "http://starrhealth.example/core/v1"
DECISION_MAP = {"approve": "APPROVE", "partial": "PARTIAL", "reject": "REJECT", "query": "QUERY"}


class CoreError(Exception):
    def __init__(self, code, msg=""):
        super().__init__(f"{code}: {msg}")
        self.code = code


def _esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _env(op: str, fields: dict) -> str:
    body = "".join(f"<{k}>{_esc(v)}</{k}>" for k, v in fields.items())
    return (f'<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope '
            f'xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"><soapenv:Body>'
            f'<{op} xmlns="{NS}">{body}</{op}></soapenv:Body></soapenv:Envelope>')


def _strip(tag):
    return tag.split("}")[-1]


def _flat(xml: str) -> dict:
    root = ET.fromstring(xml)
    return {_strip(e.tag): (e.text or "").strip() for e in root.iter()}


class CoreClient:
    def __init__(self, base_url=None, user=None, password=None, max_retries=4, backoff=1.0):
        self.base = (base_url or os.environ.get("CORE_URL", "")).rstrip("/")
        self.user = user or os.environ.get("CORE_USER", "sandbox")
        self.password = password or os.environ.get("CORE_PASSWORD", "")
        self.max_retries, self.backoff = max_retries, backoff
        self._tok, self._born, self._calls = None, 0.0, 0
        self._lock = threading.Lock()
        self.http = httpx.Client(timeout=30)
        self.log = []  # (ts, op, outcome) for the audit view

    # -- session --------------------------------------------------------
    def _post(self, op, fields):
        r = self.http.post(f"{self.base}/core", content=_env(op, fields).encode("utf-8"),
                           headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{NS}/{op}"'})
        flat = _flat(r.text) if r.text.strip().startswith("<") else {}
        if "faultstring" in flat or "Fault" in flat or flat.get("faultcode"):
            code = flat.get("faultstring") or flat.get("detail") or flat.get("faultcode") or "FAULT"
            for known in ("SESSION_EXPIRED", "POLICY_NOT_FOUND", "INVALID_REQUEST", "SYSTEM_BUSY"):
                if known in r.text:
                    code = known
            raise CoreError(code, r.text[:200])
        if r.status_code >= 500:
            raise CoreError("SYSTEM_BUSY", f"http {r.status_code}")
        return flat

    def _login(self):
        flat = self._post("Login", {"Username": self.user, "Password": self.password})
        self._tok, self._born, self._calls = flat["SessionToken"], time.time(), 0

    def _token(self):
        # proactive refresh: before the 5-minute / 25-call limits are hit
        if not self._tok or time.time() - self._born > 240 or self._calls >= 23:
            self._login()
        self._calls += 1
        return self._tok

    def call(self, op, fields):
        last = None
        for attempt in range(self.max_retries):
            try:
                with self._lock:
                    tok = self._token()
                    out = self._post(op, {"SessionToken": tok, **fields})
                self.log.append((time.time(), op, "ok"))
                return out
            except CoreError as e:
                last = e
                self.log.append((time.time(), op, e.code))
                if e.code == "SESSION_EXPIRED":
                    self._tok = None  # re-login immediately, no backoff
                    continue
                if e.code == "SYSTEM_BUSY":
                    time.sleep(self.backoff * 2 ** attempt)
                    continue
                raise
            except httpx.HTTPError as e:
                last = CoreError("NETWORK", str(e))
                time.sleep(self.backoff * 2 ** attempt)
        raise last or CoreError("UNKNOWN")

    # -- operations -----------------------------------------------------
    def get_policy(self, policy_number: str) -> dict:
        f = self.call("GetPolicy", {"PolicyNumber": policy_number})
        return {"policy_number": f["PolicyNumber"], "plan": f["Plan"], "name": f.get("MemberName"),
                "age": int(f["Age"]) if f.get("Age") else None, "gender": f.get("Gender"),
                "dob": date.fromisoformat(f["DateOfBirth"]), "sum_insured": float(f["SumInsured"]),
                "first_policy_start": date.fromisoformat(f["FirstPolicyStartDate"])}

    @staticmethod
    def request_id(claim_id: str, decision: str, amount: int, version: int = 1) -> str:
        return hashlib.sha256(f"{claim_id}|{decision}|{amount}|v{version}".encode()).hexdigest()[:32]

    def submit_decision(self, claim_id, decision, amount, remarks, version=1) -> dict:
        rid = self.request_id(claim_id, decision, int(amount), version)
        f = self.call("SubmitClaimDecision", {
            "ClaimId": claim_id, "Decision": DECISION_MAP[decision], "PayableAmount": int(amount),
            "Remarks": remarks[:480], "RequestId": rid})
        return {"request_id": rid, "reference": f.get("ReferenceNumber"), "status": f.get("Status")}

    def get_status(self, claim_id) -> dict:
        f = self.call("GetClaimStatus", {"ClaimId": claim_id})
        return {"status": f.get("Status"), "reference": f.get("ReferenceNumber"),
                "payable": float(f["PayableAmount"]) if f.get("PayableAmount") else None}
