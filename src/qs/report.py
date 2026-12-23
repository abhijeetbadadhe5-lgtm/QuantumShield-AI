"""A self-contained, print-ready HTML management report (open it in a browser, then Print -> Save as PDF).
Every value from the database is HTML-escaped: supplier text is untrusted."""
from __future__ import annotations

import datetime as dt
from html import escape as e

from . import db, engine, exports, followups, reviews, workqueue

CSS = """body{font:15px/1.5 Segoe UI,Arial,sans-serif;color:#1d2330;max-width:900px;margin:30px auto;padding:0 20px}
h1{font-size:26px;margin-bottom:0}h2{margin-top:30px;border-bottom:2px solid #dde2ec;padding-bottom:4px;font-size:19px}
.sub{color:#5b6475;margin-top:4px}table{border-collapse:collapse;width:100%;margin:10px 0}
th,td{border:1px solid #dde2ec;padding:6px 9px;text-align:left;vertical-align:top;font-size:13.5px}th{background:#f2f4f9}
.kpi{display:inline-block;margin:6px 18px 6px 0}.kpi b{font-size:26px;display:block}.note{background:#f6f8fc;border-left:4px solid #8aa0d6;
padding:8px 12px;margin:12px 0;font-size:13.5px}.hi{color:#b42318;font-weight:600}.md{color:#b54708;font-weight:600}
@media print{body{margin:0}h2{break-after:avoid}}"""

STATUS_WORDS = {"documented_supported": "Supplier documents cover this system", "unverified": "Not confirmed",
                "partial": "Possibly covered, details missing", "stale": "Evidence out of date",
                "conflicting": "Documents contradict each other", "documented_unsupported": "Supplier says not covered"}


def html_report(conn, as_of: dt.date | None = None) -> str:
    as_of = as_of or engine.today()
    org = db.get_setting(conn, "org_name", "Your organisation")
    s = engine.summary(conn, as_of)
    n = s["denominator_asset_purpose_pairs"]
    chain = db.verify_audit(conn)
    rows = exports.review_records(conn, as_of)
    queue = workqueue.build(conn, as_of)
    groups = followups.build_groups(conn, as_of)

    def kpi(label, num):
        return f'<div class="kpi"><b>{num}/{n}</b>{e(label)}</div>'

    out = [f"<!doctype html><html><head><meta charset='utf-8'><title>PQC supplier-evidence report</title>"
           f"<style>{CSS}</style></head><body>",
           f"<h1>Post-quantum supplier evidence report</h1><div class='sub'>{e(org)} &middot; as of {as_of} &middot; "
           f"{s['assets']} systems, {n} system/purpose combinations</div>",
           "<div class='note'>This report shows what supplier documents and recorded tests establish about the "
           "versions and configurations you actually run. It is not a compliance or security certification. There "
           "is deliberately no single 'readiness score': each line answers a different question.</div>",
           "<h2>Coverage</h2>",
           kpi("supplier documents cover what you run", s["documentation_supported"]),
           kpi("covered by an accepted lab test", s["accepted_lab_test_covering_installed"]),
           kpi("verified in production", s["production_verified"]),
           kpi("have a current human approval", s["human_approved_current"]),
           "<h2>Gaps (kept separate)</h2>",
           kpi("missing or incomplete evidence", s["missing_evidence"]),
           kpi("conflicting evidence", s["conflicting_evidence"]),
           kpi("expired evidence", s["expired_evidence"]),
           kpi("decisions reopened by a change", s["reopened_reviews"]),
           "<h2>Needs attention</h2>"]
    if queue:
        out.append("<table><tr><th>Priority</th><th>What</th><th>Why</th></tr>")
        for i in queue[:25]:
            cls = {1: "hi", 2: "md"}.get(i["severity"], "")
            out.append(f"<tr><td class='{cls}'>{e(workqueue.SEVERITY_LABEL[i['severity']])}</td>"
                       f"<td>{e(i['title'])}</td><td>{e(i['detail'])}</td></tr>")
        out.append("</table>")
    else:
        out.append("<p>Nothing needs attention.</p>")
    out.append("<h2>System by system</h2><table><tr><th>System</th><th>Purpose</th><th>Installed</th><th>Documents</th>"
               "<th>Evidence</th><th>Lab test</th><th>Production</th><th>Decision</th></tr>")
    for r in rows:
        out.append("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in (
            r["asset"], r["purpose"], r["installed"], STATUS_WORDS.get(r["documentation_status"], r["documentation_status"]),
            r["evidence_ids"] or "-", r["testing"], r["production_deployment"], r["decision"])) + "</tr>")
    out.append("</table><h2>Outstanding supplier questions</h2>")
    if groups:
        for g in groups:
            ren = f" (earliest renewal {e(str(g['earliest_renewal']))})" if g["earliest_renewal"] else ""
            out.append(f"<p><b>{e(g['vendor'])}</b> &middot; {e(g['gap_label'])} &middot; systems "
                       f"{e(', '.join(g['asset_ids']))}{ren}<br><i>{e(g['question']).replace(chr(10), '<br>')}</i></p>")
    else:
        out.append("<p>None.</p>")
    hist = reviews.history(conn)
    out.append("<h2>Decision history</h2>")
    if hist:
        out.append("<table><tr><th>When</th><th>System</th><th>Purpose</th><th>Decision</th><th>By</th><th>Evidence</th>"
                   "<th>Reason</th></tr>")
        for h in hist:
            out.append("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in (
                h["decided_at"], h["asset_id"], h["purpose"], h["decision"], h["reviewer"], h["evidence_ids"],
                h["rationale"])) + "</tr>")
        out.append("</table>")
    else:
        out.append("<p>No decisions recorded yet.</p>")
    head = chain["head"] or "n/a"
    out.append(f"<h2>Integrity</h2><p>Activity log: {chain['rows']} entries, chain "
               f"{'intact' if chain['ok'] else '<b class=hi>BROKEN at entry ' + str(chain['first_bad_seq']) + '</b>'}."
               f"<br>Log fingerprint (keep a copy elsewhere to detect later deletion): <code>{e(head)}</code></p>"
               "<h2>Assumptions</h2><ul>"
               f"<li>Supplier evidence older than {engine.DEFAULT_MAX_AGE_DAYS} days counts as expired.</li>"
               "<li>A mismatch in version, deployment, plan or region means the statement covers something else; it "
               "does not mean the system is unsupported.</li>"
               "<li>A decision stays valid only while the system record and the relevant supplier statements are "
               "unchanged.</li></ul></body></html>")
    return "".join(out)
