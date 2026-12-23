"""Human approval boundary. Only designated reviewers can record a decision, and an 'approved'
decision is refused unless the rules engine already finds documentation that covers the installation.
Nothing here calls a model; a model may only *propose* text a person then pastes into a rationale."""
from __future__ import annotations

import datetime as dt
import json

from . import db, engine

REVIEW_ROLES = {"reviewer", "admin"}
TEST_ACCEPT_ROLES = {"reviewer", "admin"}

APPROVAL_SCOPE_NOTE = ("Scope: supplier documentation only. Testing and production deployment are tracked "
                       "separately and are not implied by this decision.")


def _role(conn, name):
    row = conn.execute("SELECT role FROM users WHERE name=? AND active=1", (name,)).fetchone()
    return row["role"] if row else None


def record_decision(conn, asset_id, purpose, decision, reviewer, rationale, evidence_ids,
                    expires: str | None = None, as_of: dt.date | None = None, now=None) -> dict:
    as_of = as_of or engine.today()
    if _role(conn, reviewer) not in REVIEW_ROLES:
        raise PermissionError(f"'{reviewer}' is not a designated reviewer")
    if decision not in ("approved", "exception", "needs_evidence"):
        raise ValueError("decision must be approved, exception or needs_evidence")
    if not str(rationale or "").strip():
        raise ValueError("a rationale is required")
    evidence_ids = list(evidence_ids or [])
    ev = engine.evaluate(conn, asset_id, purpose, as_of)
    if decision in ("approved", "exception") and not evidence_ids:
        raise ValueError("cite at least one evidence ID")
    known = {r["id"] for r in conn.execute("SELECT id FROM claims")} | \
            {r["id"] for r in conn.execute("SELECT id FROM tests")}
    unknown = [e for e in evidence_ids if e not in known]
    if unknown:
        raise ValueError(f"unknown evidence IDs: {unknown}")
    if decision == "approved":
        doc = ev["documentation"]
        if doc["status"] != "documented_supported":
            raise ValueError(f"cannot approve: documentation status is '{doc['status']}'. "
                             "Record an exception or request evidence instead.")
        stray = [e for e in evidence_ids if e.startswith("C") and e not in doc["evidence_ids"]]
        if stray:
            raise ValueError(f"cited claims do not match this installation: {stray}")
    if decision == "exception":
        if not expires:
            raise ValueError("an exception needs an expiry date")
        if dt.date.fromisoformat(expires) <= as_of:
            raise ValueError("exception expiry must be in the future")
    at = (now or dt.datetime.now()).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO review_history(asset_id,purpose,decision,reviewer,rationale,evidence_ids,scope_note,"
        "doc_status,fingerprint,expires,decided_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (asset_id, purpose, decision, reviewer, rationale, json.dumps(evidence_ids), APPROVAL_SCOPE_NOTE,
         ev["documentation"]["status"], ev["fingerprint"], expires, at))
    db.log(conn, reviewer, f"decision:{decision}", "review", f"{asset_id}/{purpose}",
           {"evidence": evidence_ids, "fingerprint": ev["fingerprint"]}, now)
    conn.commit()
    return engine.evaluate(conn, asset_id, purpose, as_of)


def record_test(conn, test_id, asset_id, purpose, kind, tested_version, tested_config, result, test_date,
                accepted_by=None, notes="", now=None):
    if accepted_by and _role(conn, accepted_by) not in TEST_ACCEPT_ROLES:
        raise PermissionError(f"'{accepted_by}' is not a designated reviewer")
    conn.execute("INSERT OR REPLACE INTO tests VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (test_id, asset_id, purpose, kind, tested_version, json.dumps(tested_config or {}), result,
                  test_date, accepted_by, notes))
    db.log(conn, accepted_by or "system", "test_recorded", "test", test_id,
           {"asset": asset_id, "kind": kind, "result": result, "version": tested_version}, now)
    conn.commit()


def history(conn, asset_id=None):
    q = "SELECT * FROM review_history"
    args = ()
    if asset_id:
        q, args = q + " WHERE asset_id=?", (asset_id,)
    return [dict(r) for r in conn.execute(q + " ORDER BY seq", args)]
