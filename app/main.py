import json
import os
import secrets
import subprocess
import time
import uuid
from datetime import date

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import llm, policy_text, store, worker
from .soap import CoreClient, CoreError

BASE = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE, "templates"))
app = FastAPI(title="Starr Health Claims Copilot")
security = HTTPBasic()
FILES_DIR = worker.FILES_DIR
PAGE_CACHE = os.environ.get("PAGE_CACHE_DIR", "/tmp/starr_pages")


def officer(c: HTTPBasicCredentials = Depends(security)):
    u = os.environ.get("WORKBENCH_USER", "officer")
    p = os.environ.get("WORKBENCH_PASSWORD", "officer123")
    if not (secrets.compare_digest(c.username, u) and secrets.compare_digest(c.password, p)):
        raise HTTPException(401, "Invalid credentials", headers={"WWW-Authenticate": "Basic"})
    return c.username


@app.on_event("startup")
def startup():
    store.conn()
    worker.recover()


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ---------------------------------------------------------------- test hook (enabled by env flag)
def _hook_enabled():
    return os.environ.get("EVAL_HOOK_ENABLED", "1") not in ("0", "false", "False", "")


def _new_job(claim_id, policy_number, files_json, network, source):
    job_id = uuid.uuid4().hex[:16]
    now = time.time()
    store.q("""insert into claims(id,claim_id,policy_number,status,progress,network,source,files_json,created,updated)
               values(?,?,?,?,?,?,?,?,?,?)""",
            (job_id, claim_id, policy_number, "queued", "queued",
             None if network is None else int(bool(network)), source, json.dumps(files_json), now, now))
    store.audit(claim_id, source, "claim_received", {"job": job_id, "files": len(files_json.get("urls") or files_json.get("names", []))})
    worker.enqueue(job_id)
    return job_id


@app.post("/api/eval/claims")
async def eval_submit(request: Request):
    if not _hook_enabled():
        raise HTTPException(404)
    body = await request.json()
    for k in ("claim_id", "policy_number", "files"):
        if k not in body:
            raise HTTPException(422, f"missing {k}")
    job = _new_job(body["claim_id"], body["policy_number"], {"urls": body["files"]}, body.get("network"), "eval_hook")
    base = str(request.base_url).rstrip("/")
    return {"status_url": f"{base}/api/eval/claims/{job}"}


def _hook_result(r):
    res = json.loads(r["result_json"]) if r["result_json"] else None
    out = {"status": r["status"]}
    if r["status"] == "ready" and res:
        f = res["extracted"]
        out["result"] = {
            "decision": res["decision"], "payable_amount": res["payable_amount"],
            "fields": {"patient_name": f.get("patient_name"), "admission_date": f.get("admission_date"),
                       "discharge_date": f.get("discharge_date"), "diagnosis": f.get("diagnosis"),
                       "total_billed": f.get("total_billed")},
            "fraud_flags": res["fraud_flags"], "claim_type": res.get("claim_type", "inpatient"),
        }
    elif r["status"] == "failed":
        out["error"] = (r["error"] or "")[:300]
    return out


@app.get("/api/eval/claims/{job_id}")
def eval_status(job_id: str):
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    if not r:
        raise HTTPException(404)
    return _hook_result(r)


# ---------------------------------------------------------------- workbench
def _cl(r):
    d = dict(r)
    d["result"] = json.loads(d["result_json"]) if d.get("result_json") else None
    return d


@app.get("/")
def root():
    return RedirectResponse("/workbench")


@app.get("/workbench", response_class=HTMLResponse)
def queue(request: Request, who: str = Depends(officer)):
    rows = [dict(r) for r in store.q("select * from claims where source!='eval_hook' order by created desc limit 200")]
    ev = [dict(r) for r in store.q("select * from claims where source='eval_hook' order by created desc limit 50")]
    done = [r for r in rows if r["finished"] and r["status"] == "ready"]
    avg = round(sum(r["finished"] - r["created"] for r in done) / len(done), 1) if done else None
    allr = [dict(r) for r in store.q("select * from claims")]
    m = {"total": len(allr), "ready": sum(r["status"] == "ready" for r in allr),
         "queued": sum(r["status"] in ("queued", "processing") for r in allr),
         "failed": sum(r["status"] == "failed" for r in allr),
         "overridden": sum(bool(r["officer_decision"]) for r in allr),
         "avg_turnaround_s": avg,
         "by_decision": {d: sum(r["decision"] == d for r in allr) for d in ("approve", "partial", "reject", "query")}}
    return templates.TemplateResponse(request, "queue.html", {"rows": rows, "ev": ev, "m": m})


@app.get("/api/metrics")
def metrics(who: str = Depends(officer)):
    allr = [dict(r) for r in store.q("select * from claims")]
    done = [r for r in allr if r["finished"] and r["status"] == "ready"]
    return {"claims": len(allr), "ready": len(done),
            "avg_turnaround_s": round(sum(r["finished"] - r["created"] for r in done) / len(done), 2) if done else None,
            "overridden": sum(bool(r["officer_decision"]) for r in allr),
            "llm_inr_cost": llm.inr_cost()}


@app.post("/workbench/upload")
async def upload(claim_id: str = Form(...), policy_number: str = Form(...), network: str = Form("unknown"),
                 files: list[UploadFile] = File(...), who: str = Depends(officer)):
    job = uuid.uuid4().hex[:16]
    dest = os.path.join(FILES_DIR, job)
    os.makedirs(dest, exist_ok=True)
    paths, names = [], []
    for i, f in enumerate(files):
        name = f"{i:02d}_{os.path.basename(f.filename or 'file')}"
        p = os.path.join(dest, name)
        open(p, "wb").write(await f.read())
        paths.append(p); names.append(name)
    net = {"yes": True, "no": False}.get(network)
    now = time.time()
    store.q("""insert into claims(id,claim_id,policy_number,status,progress,network,source,files_json,created,updated)
               values(?,?,?,?,?,?,?,?,?,?)""",
            (job, claim_id, policy_number, "queued", "queued", None if net is None else int(net), "workbench",
             json.dumps({"paths": paths, "names": names}), now, now))
    store.audit(claim_id, who, "claim_uploaded", {"job": job, "files": names})
    worker.enqueue(job)
    return RedirectResponse(f"/workbench/claims/{job}", status_code=303)


@app.get("/workbench/claims/{job_id}", response_class=HTMLResponse)
def claim_view(job_id: str, request: Request, who: str = Depends(officer)):
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    if not r:
        raise HTTPException(404)
    c = _cl(r)
    aud = [dict(a) for a in store.q("select * from audit where claim_id=? order by ts", (c["claim_id"],))]
    for a in aud:
        a["t"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(a["ts"]))
    return templates.TemplateResponse(request, "claim.html", {"c": c, "audit": aud, "core": bool(os.environ.get("CORE_URL"))})


def _page_img(job_id, file, page):
    r = store.q("select files_json from claims where id=?", (job_id,), one=True)
    if not r:
        raise HTTPException(404)
    fj = json.loads(r["files_json"])
    for p, n in zip(fj.get("paths", []), fj.get("names", [])):
        if n == file:
            if p.lower().endswith(".pdf"):
                os.makedirs(PAGE_CACHE, exist_ok=True)
                out = os.path.join(PAGE_CACHE, f"{job_id}_{n}_{page}")
                if not os.path.exists(out + ".png"):
                    subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-r", "110", "-png", "-singlefile", p, out],
                                   check=True, timeout=60)
                return out + ".png"
            return p
    raise HTTPException(404)


@app.get("/workbench/claims/{job_id}/page/{file}/{page}")
def page_image(job_id: str, file: str, page: int, who: str = Depends(officer)):
    return FileResponse(_page_img(job_id, file, page))


@app.post("/workbench/claims/{job_id}/override")
def override(job_id: str, decision: str = Form(...), payable: int = Form(...), reason: str = Form(...),
             who: str = Depends(officer)):
    if decision not in ("approve", "partial", "reject", "query") or not reason.strip():
        raise HTTPException(422, "decision and a reason are required")
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    store.q("update claims set officer_decision=?, officer_payable=?, officer_reason=?, updated=? where id=?",
            (decision, payable, reason.strip(), time.time(), job_id))
    store.audit(r["claim_id"], who, "override",
                {"from": {"decision": r["decision"], "payable": r["payable"]},
                 "to": {"decision": decision, "payable": payable}, "reason": reason.strip()})
    return RedirectResponse(f"/workbench/claims/{job_id}", status_code=303)


@app.post("/workbench/claims/{job_id}/approve")
def approve(job_id: str, who: str = Depends(officer)):
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    store.q("update claims set officer_decision=?, officer_payable=?, officer_reason=? where id=?",
            (r["decision"], r["payable"], "Confirmed automated decision", job_id))
    store.audit(r["claim_id"], who, "officer_confirmed", {"decision": r["decision"], "payable": r["payable"]})
    return RedirectResponse(f"/workbench/claims/{job_id}", status_code=303)


@app.post("/workbench/claims/{job_id}/network")
def set_network(job_id: str, network: str = Form(...), who: str = Depends(officer)):
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    net = {"yes": 1, "no": 0}.get(network)
    store.q("update claims set network=?, status='queued', progress='re-adjudicating' where id=?", (net, job_id))
    store.audit(r["claim_id"], who, "network_set", {"network": network})
    worker.enqueue(job_id)
    return RedirectResponse(f"/workbench/claims/{job_id}", status_code=303)


@app.post("/workbench/claims/{job_id}/push")
def push(job_id: str, who: str = Depends(officer)):
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    c = worker.core()
    if not c:
        raise HTTPException(503, "CORE_URL not configured")
    decision = r["officer_decision"] or r["decision"]
    amount = r["officer_payable"] if r["officer_decision"] else r["payable"]
    ver = 1 + len(store.q("select 1 from audit where claim_id=? and action='override'", (r["claim_id"],)))
    try:
        out = c.submit_decision(r["claim_id"], decision, amount or 0,
                                (r["officer_reason"] or "Automated adjudication") + f" [{who}]", version=ver)
        store.q("update claims set core_ref=?, core_status=? where id=?", (out["reference"], out["status"], job_id))
        store.audit(r["claim_id"], who, "core_push", out)
    except CoreError as e:
        store.audit(r["claim_id"], who, "core_push_failed", str(e))
        raise HTTPException(502, str(e))
    return RedirectResponse(f"/workbench/claims/{job_id}", status_code=303)


@app.post("/workbench/claims/{job_id}/reconcile")
def reconcile(job_id: str, who: str = Depends(officer)):
    r = store.q("select * from claims where id=?", (job_id,), one=True)
    c = worker.core()
    if not c:
        raise HTTPException(503, "CORE_URL not configured")
    st = c.get_status(r["claim_id"])
    store.q("update claims set core_status=?, core_ref=coalesce(?, core_ref) where id=?",
            (st["status"], st["reference"], job_id))
    expected = r["officer_payable"] if r["officer_decision"] else r["payable"]
    ok = st["payable"] is None or int(st["payable"]) == int(expected or 0)
    store.audit(r["claim_id"], who, "core_reconcile", {**st, "matches_local": ok})
    return RedirectResponse(f"/workbench/claims/{job_id}", status_code=303)


@app.get("/workbench/audit", response_class=HTMLResponse)
def audit_log(request: Request, who: str = Depends(officer)):
    rows = [dict(a) for a in store.q("select * from audit order by id desc limit 500")]
    for a in rows:
        a["t"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(a["ts"]))
    return templates.TemplateResponse(request, "audit.html", {"rows": rows})
