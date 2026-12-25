"""SQLite store: claims, pages, bills (for duplicate detection), audit log, overrides."""
import json
import os
import sqlite3
import threading
import time

DB = os.environ.get("DATABASE_PATH", "/tmp/starr.db")
_lock = threading.RLock()
_conn = None

SCHEMA = """
create table if not exists claims(
  id text primary key, claim_id text, policy_number text, status text, progress text,
  attempts integer default 0, error text, network integer, source text,
  files_json text, result_json text, decision text, payable integer, claim_type text,
  officer_decision text, officer_payable integer, officer_reason text, core_ref text, core_status text,
  created real, updated real, finished real);
create table if not exists bills(claim_id text, bill_no text, total real, primary key(claim_id, bill_no));
create table if not exists audit(id integer primary key autoincrement, ts real, claim_id text, actor text, action text, detail text);
create table if not exists policies(policy_number text primary key, json text, fetched real);
"""


def conn():
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
            _conn = sqlite3.connect(DB, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
        return _conn


def q(sql, args=(), one=False):
    with _lock:
        cur = conn().execute(sql, args)
        rows = cur.fetchall()
        conn().commit()
        return (rows[0] if rows else None) if one else rows


def audit(claim_id, actor, action, detail=""):
    q("insert into audit(ts,claim_id,actor,action,detail) values(?,?,?,?,?)",
      (time.time(), claim_id, actor, action, detail if isinstance(detail, str) else json.dumps(detail, default=str)))


def row_to_dict(r):
    return dict(r) if r else None
