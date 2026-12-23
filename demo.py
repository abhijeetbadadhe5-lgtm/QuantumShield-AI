"""Command-line walkthrough of the brief's key distinction. Run:  python demo.py"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
from qs import db, engine, followups, reviews, seed  # noqa: E402

AS_OF = dt.date(2026, 12, 21)


def show(conn, aid, purpose, title):
    e = engine.evaluate(conn, aid, purpose, AS_OF)
    d = e["documentation"]
    print(f"\n--- {title}\n{aid} / {purpose}")
    print(f"  documentation : {d['status']}  ({'; '.join(d['reasons'])})")
    b = d["best"]
    if b:
        diff = {f: v["state"] for f, v in b["fields"].items() if v["state"] != "agree"}
        agree = [f for f, v in b["fields"].items() if v["state"] == "agree"]
        print(f"  best claim    : {b['claim_id']} ({b['location']})  agree={agree}  not-agree={diff}")
    print(f"  testing       : {e['testing']['status']} - {e['testing']['text']}")
    print(f"  deployment    : {e['deployment']['status']}")
    print(f"  decision      : {e['decision']['state']} - {e['decision']['text']}")
    return e


conn = db.connect(":memory:")
seed.base(conn)
print("=== CASE 1: payment gateway A17 (customer runs on-premises v6.2) ===")
show(conn, "A17", "key_establishment", "1. Only release note V8 (hosted v8.0, page 3) exists")
g = [x for x in followups.build_groups(conn, AS_OF) if x["vendor"] == "Paynet Systems"
     and x["purpose"] == "key_establishment"][0]
print("\n  Draft supplier question:\n  " + g["question"])

seed.step_add_onprem_evidence(conn)
show(conn, "A17", "key_establishment", "2. Supplier bulletin now explicitly covers on-premises 6.2")
show(conn, "A17", "digital_signature", "   ...but digital signatures are a different purpose")

seed.step_accept_lab_test(conn)
show(conn, "A17", "key_establishment", "3. Lab test accepted (production still unverified)")
seed.step_approve(conn)
show(conn, "A17", "key_establishment", "4. Reviewer approves (documentation scope only)")

seed.step_upgrade_a17(conn)
show(conn, "A17", "key_establishment", "5. Owner records upgrade to 6.3 -> review reopens, history kept")
print("\n  Review history (append-only):")
for h in reviews.history(conn, "A17"):
    print(f"   #{h['seq']} {h['decision']} by {h['reviewer']} at {h['decided_at']}  fp={h['fingerprint']}")

print("\n\n=== CASE 2: cloud document signing ===")
for aid in ("A22", "A23", "A24"):
    show(conn, aid, "digital_signature", f"{aid}")
reviews.record_decision(conn, "A23", "digital_signature", "approved", "Dana (reviewer)",
                        "SV1 section 2 covers enterprise plan in eu-central.", ["C-SV1-s2"], as_of=AS_OF)
print("\nReviews that depend on document SV1:", engine.affected_by_document(conn, "SV1"))
seed.step_vendor_changes_signvault_offer(conn)
print("\nVendor changes its offer ->")
for e in engine.evaluate_all(conn, AS_OF):
    if e["asset"]["vendor"] == "SignVault Cloud":
        print(f"  {e['asset']['id']:4} {e['asset']['product']:18} decision={e['decision']['state']}")
print("\nCoverage summary (numerators/denominators, no single score):")
for k, v in engine.summary(conn, AS_OF).items():
    print(f"  {k:42} {v}")
