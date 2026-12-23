"""Benchmark the optional local model on the synthetic cases that need a supplier question.
Run on YOUR machine with Ollama running:   python eval/bench_llm.py [model]     (default qwen3:4b)

It measures only what can be measured automatically: latency, how often the draft passes the validator, and the
reasons for rejection. It does NOT judge whether a draft is *good*: have a reviewer rate drafts separately.
If Ollama or the model is missing it prints that and exits - it never prints placeholder numbers."""
import datetime as dt
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
from qs import db, followups, llm  # noqa: E402

AS_OF = dt.date(2026, 12, 21)
model = sys.argv[1] if len(sys.argv) > 1 else llm.DEFAULT_MODEL
st = llm.status(model=model)
if not st["running"]:
    sys.exit(f"Ollama is not reachable ({st.get('error')}). Start it, then rerun. No results produced.")
if not st["model_installed"]:
    sys.exit(f"Model '{model}' is not installed. Run: ollama pull {model}. No results produced.")

cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
rows, rejects = [], {}
for case in cases:
    conn = db.connect(":memory:")
    db.upsert_asset(conn, {**case["asset"], "id": "A", "name": "case asset", "snapshot_date": "2026-12-01"})
    for c in json.loads(json.dumps(case["claims"])):
        did = "D-" + c["id"]
        db.add_document(conn, {"id": did, "vendor": c["vendor"], "title": "doc " + c["id"],
                               "doc_version": c.pop("doc_version", "1"), "source": "synthetic",
                               "doc_date": c.get("effective_date"),
                               "superseded_by": "NEWER" if c.pop("superseded", False) else None})
        db.upsert_claim(conn, {**c, "document_id": did})
    for g in followups.build_groups(conn, AS_OF):
        t0 = time.perf_counter()
        r = llm.draft_question(g["facts"], g["question"], model=model)
        rows.append((case["id"], r["source"], time.perf_counter() - t0))
        if r["source"] == "template":
            rejects[r["reason"].split(";")[0]] = rejects.get(r["reason"].split(";")[0], 0) + 1

n = len(rows)
ok = sum(1 for r in rows if r[1] == "model")
lat = [r[2] for r in rows]
print(f"model                  : {model}")
print(f"questions drafted      : {n} (cases that needed a supplier question)")
print(f"passed validation      : {ok}/{n}  (rest fell back to the template)")
print(f"latency per draft (s)  : median {statistics.median(lat):.1f}, max {max(lat):.1f}")
for reason, k in sorted(rejects.items(), key=lambda x: -x[1]):
    print(f"  rejected x{k}: {reason}")
print("Not measured here: draft quality, reviewer time saved, RAM (check Task Manager while it runs).")
