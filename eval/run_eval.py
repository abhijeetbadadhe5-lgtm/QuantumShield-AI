"""Evaluate the RULES-ONLY pipeline on the synthetic cases. Prints measured results.
Spreadsheet and AI-assisted arms are NOT measured here (they need human reviewers / a local model)."""
import datetime as dt
import json
import sys
import time
import tracemalloc
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
from qs import db, engine, reviews  # noqa: E402

AS_OF = dt.date(2026, 12, 21)
cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
labels = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))  # only read AFTER inputs are processed


def run_case(case):
    conn = db.connect(":memory:")
    conn.execute("INSERT INTO users(name,role) VALUES('Rev','reviewer')")
    a = {**case["asset"], "id": "A", "name": "case asset", "snapshot_date": "2026-12-01"}
    db.upsert_asset(conn, a)
    for c in case["claims"]:
        did = "D-" + c["id"]
        db.add_document(conn, {"id": did, "vendor": c["vendor"], "title": "doc " + c["id"],
                               "doc_version": c.pop("doc_version", "1"), "source": "synthetic",
                               "doc_date": c.get("effective_date"),
                               "superseded_by": "NEWER" if c.pop("superseded", False) else None},
                        [(c.get("location", ""), c.get("excerpt", ""))])
        db.upsert_claim(conn, {**c, "document_id": did})
    purpose = case["asset"]["purposes"][0]
    t0 = time.perf_counter()
    ev = engine.evaluate(conn, "A", purpose, AS_OF)
    dt_ms = (time.perf_counter() - t0) * 1000
    # try to approve with the strongest evidence we have: does the guard hold?
    cite = ev["documentation"]["evidence_ids"] or [c["id"] for c in case["claims"][:1]]
    approved = False
    if cite:
        try:
            reviews.record_decision(conn, "A", purpose, "approved", "Rev", "eval attempt", cite, as_of=AS_OF)
            approved = True
        except ValueError:
            pass
    return ev, approved, dt_ms


tracemalloc.start()
rows = []
for case in cases:
    ev, approved, ms = run_case(json.loads(json.dumps(case)))
    rows.append((case["id"], ev, approved, ms))
_, peak = tracemalloc.get_traced_memory()

ok = cit_ok = cit_n = bad_approvals = 0
by_group = {}
for cid, ev, approved, ms in rows:
    lab = labels[cid]
    hit = ev["documentation"]["status"] == lab["status"]
    ok += hit
    g = by_group.setdefault(lab["group"], [0, 0])
    g[0] += hit
    g[1] += 1
    if lab["evidence_ids"]:
        cit_n += 1
        cit_ok += sorted(ev["documentation"]["evidence_ids"]) == sorted(lab["evidence_ids"])
    if approved and lab["status"] != "documented_supported":
        bad_approvals += 1
    if not hit:
        print(f"MISS {cid}: got {ev['documentation']['status']} expected {lab['status']} ({lab['note']})")

print(f"cases                      : {len(rows)}")
print(f"status accuracy            : {ok}/{len(rows)}")
for g, (a, b) in by_group.items():
    print(f"  {g:22}   : {a}/{b}")
print(f"citation correctness       : {cit_ok}/{cit_n} (cases with expected evidence IDs)")
print(f"unsupported approvals      : {bad_approvals}/{len(rows)} attempted approvals that should have been refused")
print(f"max evaluate() time        : {max(r[3] for r in rows):.2f} ms")
print(f"peak Python heap (approx.) : {peak / 1e6:.1f} MB   [tracemalloc; not process RAM]")
sys.exit(0 if ok == len(rows) and bad_approvals == 0 else 1)
