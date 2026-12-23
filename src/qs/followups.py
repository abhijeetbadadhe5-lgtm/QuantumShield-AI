"""Supplier follow-up questions. Template-based (works without AI); grouped per vendor + purpose + gap."""
from __future__ import annotations

import datetime as dt
import json

from . import auth, db, engine

PURPOSE_LABEL = {"key_establishment": "post-quantum key establishment (key agreement)",
                 "digital_signature": "post-quantum digital signatures",
                 "certificate": "post-quantum certificates"}

GAP_LABEL = {
    "no_evidence": "No supplier statement found",
    "wrong_purpose_only": "Supplier statements cover a different purpose",
    "scope_mismatch": "Supplier statement covers a different release, deployment, plan or region",
    "unknown_fields": "Supplier statement leaves scope fields unstated",
    "stale_evidence": "Evidence is expired or superseded",
    "conflict": "Supplier documents contradict each other",
}


def _install_line(a):
    bits = [a["product"], f"version {a['version']}" if a.get("version") else "(version not recorded)"]
    extra = [x for x in (a.get("deployment"), a.get("edition"), a.get("plan"), a.get("region")) if x]
    return " ".join(bits) + (f" ({', '.join(extra)})" if extra else "")


def draft_question(vendor, purpose, gap, evs: list[dict]) -> str:
    """Deterministic template. Cites the document and page when a near-match exists."""
    plabel = PURPOSE_LABEL.get(purpose, purpose)
    lines = [_install_line(e["asset"]) for e in evs]
    scope = lines[0] if len(lines) == 1 else "the installations listed below"
    cite = ""
    best = evs[0]["documentation"]["best"]
    if best and gap in ("scope_mismatch", "unknown_fields", "stale_evidence", "conflict"):
        cite = (f" We read {best['doc_title']} ({best['doc_version']}), {best['location']}, "
                f"which does not settle this installation.")
    diff = sorted({f for e in evs for f, v in (e["documentation"]["best"] or {"fields": {}})["fields"].items()
                   if v["state"] in ("differ", "unknown")})
    diff_txt = f" Specifically unclear: {', '.join(diff)}." if diff else ""
    q = (f"{vendor}: does your statement on {plabel} cover {scope}?{cite}{diff_txt} "
         "Please provide the supported versions, required settings and dated test evidence. "
         "If an upgrade is necessary, which release and what delivery date can you confirm?")
    if len(lines) > 1:
        q += "\nAffected installations:\n" + "\n".join(f"- {e['asset']['id']}: {l}" for e, l in zip(evs, lines))
    return q


def group_facts(vendor, purpose, gap, evs: list[dict]) -> dict:
    """Plain, JSON-safe facts about a group. This is all an optional language model is ever shown, and what
    its draft is validated against."""
    best = evs[0]["documentation"]["best"]
    return {
        "vendor": vendor, "purpose": PURPOSE_LABEL.get(purpose, purpose), "purpose_key": purpose,
        "gap": GAP_LABEL[gap],
        "installs": [{"id": e["asset"]["id"], "product": e["asset"]["product"], "version": e["asset"].get("version") or "",
                      "deployment": e["asset"].get("deployment") or "", "plan": e["asset"].get("plan") or "",
                      "region": e["asset"].get("region") or ""} for e in evs],
        "unclear_fields": sorted({f for e in evs for f, v in (e["documentation"]["best"] or {"fields": {}})["fields"].items()
                                  if v["state"] in ("differ", "unknown")}),
        "source": ({"document": best["doc_title"], "doc_version": best["doc_version"], "location": best["location"],
                    "excerpt": best["excerpt"]} if best else None),
    }


def build_groups(conn, as_of=None) -> list[dict]:
    """One draft question per (vendor, purpose, gap). Repeated questions for the same supplier are merged."""
    groups: dict[tuple, list[dict]] = {}
    for e in engine.evaluate_all(conn, as_of):
        gap = e["documentation"]["gap"]
        if gap in ("none", "excluded"):
            continue
        key = (e["asset"]["vendor"], e["purpose"], gap)
        groups.setdefault(key, []).append(e)
    out = []
    for (vendor, purpose, gap), evs in sorted(groups.items()):
        renewals = [a for a in (e["asset"].get("renewal_date") for e in evs) if a]
        out.append({"group_key": f"{vendor}|{purpose}|{gap}", "vendor": vendor, "purpose": purpose, "gap": gap,
                    "gap_label": GAP_LABEL[gap], "asset_ids": [e["asset"]["id"] for e in evs],
                    "earliest_renewal": min(renewals) if renewals else None,
                    "facts": group_facts(vendor, purpose, gap, evs),
                    "question": draft_question(vendor, purpose, gap, evs)})
    return out


def create_task(conn, group: dict, owner: str, next_action: str, due_date: str, actor="system", now=None):
    at = (now or dt.datetime.now()).isoformat(timespec="seconds")
    cur = conn.execute(
        "INSERT INTO tasks(group_key,vendor,purpose,gap,question,asset_ids,owner,next_action,due_date,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (group["group_key"], group["vendor"], group["purpose"], group["gap"], group["question"],
         json.dumps(group["asset_ids"]), owner, next_action, due_date, at))
    db.log(conn, actor, "create", "task", cur.lastrowid, {"group": group["group_key"], "owner": owner}, now)
    conn.commit()
    return cur.lastrowid


def update_task(conn, actor: str, task_id: int, status: str | None = None, owner: str | None = None,
                due_date: str | None = None, now=None):
    auth.require(conn, actor, "manage_questions")
    if status is not None and status not in ("open", "sent", "answered", "closed"):
        raise ValueError("unknown status")
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        raise ValueError("unknown task")
    new = {"status": status or row["status"], "owner": owner if owner is not None else row["owner"],
           "due_date": due_date or row["due_date"]}
    conn.execute("UPDATE tasks SET status=?, owner=?, due_date=? WHERE id=?",
                 (new["status"], new["owner"], new["due_date"], task_id))
    db.log(conn, actor, "task_updated", "task", task_id, new, now)
    conn.commit()
