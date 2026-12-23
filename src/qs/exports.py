"""CSV/JSON import with validation, and exports (review records, supplier questions, management summary)."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json

from . import db, engine, followups, reviews

MAX_BYTES = 2_000_000
ASSET_REQUIRED = ["id", "name", "vendor", "product"]
ASSET_TEMPLATE = ["id", "source_id", "name", "vendor", "product", "edition", "version", "deployment", "region",
                  "plan", "owner", "purposes", "snapshot_date", "renewal_date"]


def template_csv() -> str:
    return ",".join(ASSET_TEMPLATE) + "\nA99,CMDB-99,Example service,Example Vendor,Example Product,Enterprise,1.0," \
           "hosted,eu-central,standard,Team name,key_establishment|digital_signature,2026-12-01,2027-06-30\n"


def import_assets(conn, raw: bytes, fmt: str, actor="import", now=None) -> dict:
    """Validate then load. Imported text is treated as data: size-limited, parsed, never executed."""
    if len(raw) > MAX_BYTES:
        raise ValueError(f"file larger than {MAX_BYTES} bytes")
    try:
        text = raw.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text))) if fmt == "csv" else json.loads(text)
    except (UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"unreadable {fmt} file: {e}")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("expected a list of asset records")
    report = {"added": [], "updated": [], "duplicates_in_file": [], "missing_fields": [], "unknown_columns": []}
    known = set(ASSET_TEMPLATE) | {"config", "data_protection", "depends_on"}
    seen = set()
    for r in rows:
        report["unknown_columns"] += [c for c in r if c not in known and c not in report["unknown_columns"]]
        miss = [f for f in ASSET_REQUIRED if not str(r.get(f) or "").strip()]
        if miss:
            report["missing_fields"].append({"id": r.get("id"), "missing": miss})
            continue
        if r["id"] in seen:
            report["duplicates_in_file"].append(r["id"])
            continue
        seen.add(r["id"])
        rec = {k: r.get(k) for k in known if k in r}
        rec["id"], rec["name"] = r["id"], r["name"]
        if isinstance(rec.get("purposes"), str):
            rec["purposes"] = [p.strip() for p in rec["purposes"].split("|") if p.strip()]
        existed = conn.execute("SELECT 1 FROM assets WHERE id=?", (r["id"],)).fetchone()
        db.upsert_asset(conn, rec, actor, now)
        report["updated" if existed else "added"].append(r["id"])
    return report


def review_records(conn, as_of=None) -> list[dict]:
    out = []
    for e in engine.evaluate_all(conn, as_of):
        d = e["documentation"]
        out.append({"asset_id": e["asset"]["id"], "asset": e["asset"]["name"], "purpose": e["purpose"],
                    "installed": f"{e['asset']['product']} {e['asset']['version']} {e['asset']['deployment']}",
                    "documentation_status": d["status"], "documentation_reasons": "; ".join(d["reasons"]),
                    "evidence_ids": "|".join(d["evidence_ids"]), "testing": e["testing"]["status"],
                    "production_deployment": e["deployment"]["status"], "decision": e["decision"]["state"],
                    "decision_note": e["decision"]["text"], "evidence_fingerprint": e["fingerprint"],
                    "as_of": e["as_of"]})
    return out


def to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def management_summary(conn, as_of=None) -> str:
    as_of = as_of or engine.today()
    s = engine.summary(conn, as_of)
    n = s["denominator_asset_purpose_pairs"]
    g = followups.build_groups(conn, as_of)
    lines = [f"# PQC vendor-evidence summary - {as_of}", "",
             f"Scope: {s['assets']} assets, {n} asset/purpose pairs (denominator for every figure below).",
             "Fictional demo data unless you loaded your own records.", "",
             "## Coverage (numerator / denominator)",
             f"- Supplier documentation covers installed version and configuration: {s['documentation_supported']}/{n}",
             f"- Accepted lab test covering the installed version: {s['accepted_lab_test_covering_installed']}/{n}",
             f"- Production deployment verified: {s['production_verified']}/{n}",
             f"- Current human approval (documentation scope): {s['human_approved_current']}/{n}", "",
             "## Gaps (shown separately, not combined)",
             f"- Missing or incomplete evidence: {s['missing_evidence']}/{n}",
             f"- Conflicting evidence: {s['conflicting_evidence']}/{n}",
             f"- Expired or superseded evidence: {s['expired_evidence']}/{n}",
             f"- Reviews reopened by a change: {s['reopened_reviews']}/{n}", "",
             "## Outstanding supplier questions"]
    for x in g:
        lines.append(f"- **{x['vendor']}** / {x['purpose']} / {x['gap_label']} - assets {', '.join(x['asset_ids'])}"
                     + (f" (earliest renewal {x['earliest_renewal']})" if x["earliest_renewal"] else ""))
    lines += ["", "## Assumptions",
              f"- Evidence older than {engine.DEFAULT_MAX_AGE_DAYS} days is treated as expired.",
              "- 'Supported by documentation' is not a compliance or security certification.",
              "- Decisions are valid only while the asset record and relevant supplier claims are unchanged."]
    return "\n".join(lines) + "\n"


def full_export(conn, as_of=None) -> str:
    return json.dumps({
        "exported": dt.datetime.now().isoformat(timespec="seconds"),
        "review_records": review_records(conn, as_of),
        "decision_history": reviews.history(conn),
        "outstanding_questions": followups.build_groups(conn, as_of),
        "audit_log": [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY seq")],
    }, indent=1, default=str)
