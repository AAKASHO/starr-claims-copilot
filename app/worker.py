"""Async job runner: DB-backed queue, bounded worker pool, retries with backoff, progress steps."""
import json
import os
import shutil
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

from . import llm, pipeline, policy_text, store
from .soap import CoreClient, CoreError

MAX_ATTEMPTS = 3
POOL = ThreadPoolExecutor(max_workers=int(os.environ.get("WORKERS", "2")))
FILES_DIR = os.environ.get("FILES_DIR", "/tmp/starr_files")
_core = None


def core() -> CoreClient | None:
    global _core
    if _core is None and os.environ.get("CORE_URL"):
        _core = CoreClient()
    return _core


def set_progress(job_id, progress, status=None):
    if status:
        store.q("update claims set progress=?, status=?, updated=? where id=?", (progress, status, time.time(), job_id))
    else:
        store.q("update claims set progress=?, updated=? where id=?", (progress, time.time(), job_id))


def get_member(policy_number):
    """Member record from the core system (cached); None if the core is unreachable."""
    r = store.q("select json from policies where policy_number=?", (policy_number,), one=True)
    if r:
        m = json.loads(r["json"])
        m["dob"] = date.fromisoformat(m["dob"]); m["first_policy_start"] = date.fromisoformat(m["first_policy_start"])
        return m
    c = core()
    if not c:
        return None
    m = c.get_policy(policy_number)
    store.q("insert or replace into policies values(?,?,?)",
            (policy_number, json.dumps(m, default=str), time.time()))
    return m


def download(urls, dest):
    paths, names = [], []
    with httpx.Client(follow_redirects=True, timeout=60) as h:
        for i, u in enumerate(urls):
            base = os.path.basename(u.split("?")[0]) or f"file{i}"
            name = f"{i:02d}_{base}"
            r = h.get(u)
            r.raise_for_status()
            p = os.path.join(dest, name)
            open(p, "wb").write(r.content)
            paths.append(p); names.append(name)
    return paths, names


def hospital_network(name):
    if not name:
        return None
    r = store.q("select network from hospitals where name=?", (name,), one=True) if _has_hosp() else None
    return None if not r else bool(r["network"])


def _has_hosp():
    store.q("create table if not exists hospitals(name text primary key, network integer)")
    return True


def run_job(job_id):
    row = store.q("select * from claims where id=?", (job_id,), one=True)
    if not row:
        return
    for attempt in range(1, MAX_ATTEMPTS + 1):
        store.q("update claims set attempts=?, status='processing', error=null where id=?", (attempt, job_id))
        try:
            files = json.loads(row["files_json"])
            dest = os.path.join(FILES_DIR, job_id)
            os.makedirs(dest, exist_ok=True)
            if files.get("urls"):
                set_progress(job_id, "downloading files")
                paths, names = download(files["urls"], dest)
                store.q("update claims set files_json=? where id=?",
                        (json.dumps({"paths": paths, "names": names}), job_id))
            else:
                paths, names = files["paths"], files["names"]
            set_progress(job_id, "member lookup")
            try:
                member = get_member(row["policy_number"])
            except (CoreError, httpx.HTTPError) as e:
                member = None
                store.audit(row["claim_id"], "system", "core_lookup_failed", str(e))
            seen = [dict(r) for r in store.q("select claim_id, bill_no from bills")]
            net = None if row["network"] is None else bool(row["network"])
            res = pipeline.process_files(row["claim_id"], row["policy_number"], paths, names, member, seen,
                                         network=net, on_step=lambda s: set_progress(job_id, s))
            hosp = res["extracted"].get("bill_hospital")
            if net is None and hosp:
                hn = hospital_network(hosp)
                if hn is not None:
                    res = pipeline.process_files(row["claim_id"], row["policy_number"], paths, names, member,
                                                 seen, network=hn)
                    store.q("update claims set network=? where id=?", (int(hn), job_id))
            # clause citations: real policy text for every clause the rules applied
            plan = (res["adjudication"] or {}).get("plan") or (member or {}).get("plan") or res["extracted"].get("plan")
            plan_key = str(plan).lower() if plan else None
            if res.get("adjudication") and plan_key in ("smart", "family", "senior"):
                res["citations"] = [policy_text.cite(plan_key, c) for c in res["adjudication"]["clauses"]]
                ex = llm.explain_decision({"decision": res["decision"], "payable": res["payable_amount"],
                                           "reason": res["reason"]}, res["citations"])
                if ex:
                    res["llm_explanation"] = ex
            for b in res["extracted"].get("bills", []):
                if b.get("bill_no"):
                    store.q("insert or ignore into bills values(?,?,?)", (row["claim_id"], b["bill_no"], b.get("total")))
            store.q("""update claims set status='ready', progress='done', result_json=?, decision=?, payable=?,
                       claim_type=?, finished=?, updated=? where id=?""",
                    (json.dumps(res, default=str), res["decision"], res["payable_amount"], res["claim_type"],
                     time.time(), time.time(), job_id))
            store.audit(row["claim_id"], "system", "auto_decision",
                        {"decision": res["decision"], "payable": res["payable_amount"], "flags": res["fraud_flags"],
                         "rules": (res["adjudication"] or {}).get("rules_version"), "attempt": attempt})
            return
        except Exception as e:  # retry with backoff; final failure is recorded, never raised to the API
            store.audit(row["claim_id"], "system", "attempt_failed", f"{attempt}: {e}")
            if attempt == MAX_ATTEMPTS:
                store.q("update claims set status='failed', error=?, progress='failed', finished=?, updated=? where id=?",
                        (f"{e}\n{traceback.format_exc()[-800:]}", time.time(), time.time(), job_id))
                return
            set_progress(job_id, f"retrying (attempt {attempt + 1})")
            time.sleep(2 ** attempt)


def enqueue(job_id):
    POOL.submit(run_job, job_id)


def recover():
    """On startup, re-queue anything that was queued/processing when the process died."""
    for r in store.q("select id from claims where status in ('queued','processing')"):
        enqueue(r["id"])
