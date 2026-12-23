"""'What needs my attention today?' - turns the data into a short, ordered to-do list in plain language."""
from __future__ import annotations

import datetime as dt

from . import db, engine

HIGH, MEDIUM, LOW = 1, 2, 3
SEVERITY_LABEL = {HIGH: "Act now", MEDIUM: "Soon", LOW: "Keep an eye on"}
PURPOSE_WORDS = {"key_establishment": "key agreement", "digital_signature": "digital signatures",
                 "certificate": "certificates"}


def _days(date_text, as_of):
    return (dt.date.fromisoformat(date_text[:10]) - as_of).days if date_text else None


def build(conn, as_of: dt.date | None = None, max_age_days: int = engine.DEFAULT_MAX_AGE_DAYS) -> list[dict]:
    as_of = as_of or engine.today()
    items: list[dict] = []

    def add(sev, kind, title, detail, asset_id=None, purpose=None, where="Check a claim"):
        items.append({"severity": sev, "kind": kind, "title": title, "detail": detail, "asset_id": asset_id,
                      "purpose": purpose, "where": where})

    evs = engine.evaluate_all(conn, as_of, max_age_days)
    missing = 0
    for e in evs:
        a, p = e["asset"], e["purpose"]
        what = f"{a['name']} ({PURPOSE_WORDS.get(p, p)})"
        d, dec = e["documentation"], e["decision"]
        ren = _days(a.get("renewal_date"), as_of)

        if dec["state"] == "reopened":
            add(HIGH, "reopened", f"Re-check needed: {what}",
                "An earlier decision no longer applies because the system record or the supplier's evidence "
                "changed. Look at what changed and decide again.", a["id"], p)
        elif dec["state"] == "exception_expired":
            add(HIGH, "exception_expired", f"Exception has expired: {what}", dec["text"] + ". Renew or resolve it.",
                a["id"], p)
        elif dec["state"] == "exception":
            left = _days(dec["last"]["expires"], as_of)
            if left is not None and left <= 30:
                add(MEDIUM, "exception_expiring", f"Exception ends in {left} days: {what}",
                    "Decide whether to renew it or have the supplier evidence in place by then.", a["id"], p)

        if d["status"] == "conflicting":
            add(HIGH, "conflict", f"Supplier documents contradict each other: {what}",
                "One document says this is covered and another says it is not. Ask the supplier which is current.",
                a["id"], p)
        elif d["status"] == "stale":
            add(MEDIUM, "stale", f"Supplier evidence is out of date: {what}", "; ".join(d["reasons"]), a["id"], p)

        if e["name_hints"]:
            h = e["name_hints"][0]
            add(MEDIUM, "name_hint", f"Is this the same {h['kind']}? '{h['in_inventory']}' vs '{h['in_documents']}'",
                f"Supplier documents name a {h['kind']} that looks like yours. If they are the same, link the names "
                "so the evidence is matched. Until then this shows as 'no evidence'.", a["id"], p)

        needs = d["status"] in ("unverified", "partial", "stale", "conflicting") \
            and dec["state"] not in ("approved", "exception")
        if needs and ren is not None and 0 <= ren <= 90:
            add(HIGH if ren <= 30 else MEDIUM, "renewal", f"Renewal in {ren} days with no confirmed support: {what}",
                f"Renewal date {a['renewal_date']}. Send the supplier question now so you have an answer before you "
                "sign.", a["id"], p, "Supplier questions")
        if d["status"] in ("unverified", "partial") and d["gap"] in ("no_evidence", "wrong_purpose_only", "scope_mismatch",
                                                                      "unknown_fields"):
            missing += 1

        if d["status"] == "documented_supported" and d["evidence_ids"]:
            for cid in d["evidence_ids"]:
                row = conn.execute("SELECT effective_date, support_end FROM claims WHERE id=?", (cid,)).fetchone()
                if not row:
                    continue
                left_vals = []
                if row["support_end"]:
                    left_vals.append(("the supplier's support period ends", _days(row["support_end"], as_of)))
                if row["effective_date"]:
                    left_vals.append(("the evidence becomes too old to rely on",
                                      _days(row["effective_date"], as_of) * -1 + max_age_days))
                for why, left in left_vals:
                    if left is not None and 0 <= left <= 60:
                        add(LOW, "evidence_expiring", f"In {left} days {why}: {what}",
                            "Ask the supplier to confirm the statement is still current.", a["id"], p)

    if missing:
        add(LOW, "missing", f"{missing} system/purpose combination(s) have no matching supplier evidence yet",
            "See Supplier questions for ready-to-send drafts.", where="Supplier questions")

    for t in conn.execute("SELECT * FROM tasks WHERE status IN ('open','sent') ORDER BY due_date"):
        left = _days(t["due_date"], as_of)
        if left is None:
            continue
        who = t["owner"] or "unassigned"
        if left < 0:
            add(HIGH, "task_overdue", f"Overdue by {-left} days: {t['next_action']} ({t['vendor']})",
                f"Owner: {who}. Due {t['due_date']}.", where="Supplier questions")
        elif left <= 7:
            add(MEDIUM, "task_due", f"Due in {left} days: {t['next_action']} ({t['vendor']})",
                f"Owner: {who}. Due {t['due_date']}.", where="Supplier questions")

    items.sort(key=lambda i: (i["severity"], i["kind"], i["title"]))
    return items
