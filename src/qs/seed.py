"""Fictional demo data. Every vendor, product and document here is invented."""
from __future__ import annotations

import datetime as dt

from . import db, reviews

SNAP = "2026-12-01"


def base(conn):
    for name, role in [("Priya (software owner)", "owner"), ("Sam (vendor-risk analyst)", "analyst"),
                       ("Dana (reviewer)", "reviewer"), ("Lee (migration lead)", "admin")]:
        conn.execute("INSERT OR IGNORE INTO users(name,role) VALUES(?,?)", (name, role))
    A = lambda **k: db.upsert_asset(conn, {"snapshot_date": SNAP, "source_id": "CMDB-" + k["id"], **k}, "seed")
    A(id="A17", name="Payments gateway (EU)", vendor="Paynet Systems", product="Paynet Gateway", edition="Enterprise",
      version="6.2", deployment="on_premises", region="eu-central", plan="", owner="Payments team",
      config={"tls_profile": "default"}, purposes=["key_establishment", "digital_signature"],
      data_protection="PCI cardholder data", renewal_date="2027-03-31")
    A(id="A18", name="Payments gateway (sandbox)", vendor="Paynet Systems", product="Paynet Gateway",
      edition="Enterprise", version="8.0", deployment="hosted", region="eu-central", owner="Payments team",
      config={}, purposes=["key_establishment"], data_protection="test data", renewal_date="2027-03-31")
    A(id="A22", name="Contract signing (APAC)", vendor="SignVault Cloud", product="SignVault Sign", edition="",
      version="", deployment="hosted", region="ap-south", plan="standard", owner="Legal operations",
      config={}, purposes=["digital_signature"], data_protection="signed contracts", renewal_date="2027-06-30")
    A(id="A23", name="Contract signing (EU)", vendor="SignVault Cloud", product="SignVault Sign", edition="",
      version="", deployment="hosted", region="eu-central", plan="enterprise", owner="Legal operations",
      config={}, purposes=["digital_signature"], data_protection="signed contracts", renewal_date="2027-06-30")
    A(id="A24", name="Document archive", vendor="SignVault Cloud", product="SignVault Archive", edition="",
      version="", deployment="hosted", region="eu-central", plan="standard", owner="Legal operations",
      config={}, purposes=["digital_signature"], data_protection="signed contracts", renewal_date="2027-06-30")
    db.add_document(conn, {"id": "V8", "vendor": "Paynet Systems", "title": "Paynet Gateway release note V8",
                           "doc_version": "8.0-rev2", "source": "supplier release note (fictional)",
                           "doc_date": "2026-10-15"},
                    [("page 3", "Hosted v8.0 supports hybrid ML-KEM key agreement for client connections.")], "seed")
    db.upsert_claim(conn, {"id": "C-V8-p3", "document_id": "V8", "location": "page 3",
                           "excerpt": "Hosted v8.0 supports hybrid ML-KEM key agreement.", "vendor": "Paynet Systems",
                           "product": "Paynet Gateway", "version_spec": "8.0", "deployment": "hosted",
                           "edition": "any", "region": "any", "plan": "any", "purpose": "key_establishment",
                           "claim_type": "supports", "effective_date": "2026-10-15",
                           "confirmed_by": "Dana (reviewer)", "confirmed_on": "2026-10-20"}, "seed")
    db.add_document(conn, {"id": "SV1", "vendor": "SignVault Cloud", "title": "SignVault Sign enterprise PQC offer",
                           "doc_version": "2026-09", "source": "supplier product page (fictional)",
                           "doc_date": "2026-09-10"},
                    [("section 2", "PQC signatures are available on the Enterprise plan in region eu-central only.")],
                    "seed")
    db.upsert_claim(conn, {"id": "C-SV1-s2", "document_id": "SV1", "location": "section 2",
                           "excerpt": "PQC signatures on the Enterprise plan in eu-central only.",
                           "vendor": "SignVault Cloud", "product": "SignVault Sign", "version_spec": "any",
                           "deployment": "hosted", "edition": "any", "region": "eu-central", "plan": "enterprise",
                           "purpose": "digital_signature", "claim_type": "supports", "effective_date": "2026-09-10",
                           "confirmed_by": "Dana (reviewer)", "confirmed_on": "2026-09-15"}, "seed")
    conn.commit()


# ---- the A17 story, one step at a time ---------------------------------------------------------

def step_add_onprem_evidence(conn):
    db.add_document(conn, {"id": "V6B", "vendor": "Paynet Systems", "title": "Paynet Gateway 6.2 security bulletin",
                           "doc_version": "2026-12", "source": "supplier bulletin (fictional)",
                           "doc_date": "2026-12-10"},
                    [("section 4", "On-premises 6.2 supports hybrid ML-KEM key agreement.")], "Sam (vendor-risk analyst)")
    db.upsert_claim(conn, {"id": "C-V6B-s4", "document_id": "V6B", "location": "section 4",
                           "excerpt": "On-premises 6.2 supports hybrid ML-KEM key agreement.",
                           "vendor": "Paynet Systems", "product": "Paynet Gateway", "version_spec": "6.2",
                           "deployment": "on_premises", "edition": "any", "region": "any", "plan": "any",
                           "purpose": "key_establishment", "claim_type": "supports", "effective_date": "2026-12-10",
                           "confirmed_by": "Dana (reviewer)", "confirmed_on": "2026-12-12"},
                    "Sam (vendor-risk analyst)")


def step_accept_lab_test(conn):
    reviews.record_test(conn, "T-A17-1", "A17", "key_establishment", "lab", "6.2", {"tls_profile": "default"},
                        "pass", "2026-12-15", accepted_by="Dana (reviewer)", notes="staging replica of A17")


def step_approve(conn):
    return reviews.record_decision(conn, "A17", "key_establishment", "approved", "Dana (reviewer)",
                                   "Bulletin section 4 explicitly covers on-premises 6.2. Documentation only.",
                                   ["C-V6B-s4"], as_of=dt.date(2026, 12, 21))


def step_upgrade_a17(conn):
    a = dict(conn.execute("SELECT * FROM assets WHERE id='A17'").fetchone())
    a["version"] = "6.3"
    db.upsert_asset(conn, a, "Priya (software owner)")


def step_vendor_changes_signvault_offer(conn):
    c = dict(conn.execute("SELECT * FROM claims WHERE id='C-SV1-s2'").fetchone())
    c["region"] = "eu-central|us-east"
    c["excerpt"] = "PQC signatures on the Enterprise plan in eu-central and us-east."
    db.upsert_claim(conn, c, "Sam (vendor-risk analyst)")
