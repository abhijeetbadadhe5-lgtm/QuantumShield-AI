import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from qs import db, engine, followups, matcher, reviews, seed  # noqa: E402

AS_OF = dt.date(2026, 12, 21)


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    seed.base(c)
    return c


def ev(c, aid="A17", purpose="key_establishment"):
    return engine.evaluate(c, aid, purpose, AS_OF)


# ---- version parsing -------------------------------------------------------------------------
@pytest.mark.parametrize("inst,spec,expected", [
    ("6.2", "6.2", True), ("6.2.5", "6.2", True), ("6.3", "6.2", False), ("v6.2", "6.x", True),
    ("6.4.1", ">=6.0,<7.0", True), ("7.0", ">=6.0,<7.0", False), ("6.2", "6.2|8.0", True),
    ("six", "6.2", None), ("6.2", "latest", None), ("", "6.2", None)])
def test_version_in_spec(inst, spec, expected):
    assert matcher.version_in_spec(inst, spec) is expected


# ---- case 1: payment gateway A17 -------------------------------------------------------------
def test_a17_both_mismatches_unverified_not_unsupported(conn):
    e = ev(conn)
    assert e["documentation"]["status"] == "unverified"
    fields = e["documentation"]["best"]["fields"]
    assert fields["version"]["state"] == "differ" and fields["deployment"]["state"] == "differ"
    assert e["testing"]["status"] == "none"
    assert e["documentation"]["status"] != "documented_unsupported"


def test_a17_question_is_precise_and_cites_source(conn):
    g = [x for x in followups.build_groups(conn, AS_OF)
         if x["vendor"] == "Paynet Systems" and x["purpose"] == "key_establishment"][0]
    q = g["question"]
    assert "6.2" in q and "on_premises" in q and "page 3" in q and "V8" in q
    assert "dated test evidence" in q


def test_a17_onprem_evidence_changes_only_key_agreement(conn):
    seed.step_add_onprem_evidence(conn)
    assert ev(conn)["documentation"]["status"] == "documented_supported"
    assert ev(conn, purpose="digital_signature")["documentation"]["status"] == "unverified"
    assert ev(conn)["deployment"]["status"] == "none"  # production still unverified
    assert ev(conn)["testing"]["status"] == "none"


def test_supported_docs_do_not_imply_test_or_production(conn):
    seed.step_add_onprem_evidence(conn)
    seed.step_accept_lab_test(conn)
    e = ev(conn)
    assert e["testing"]["status"] == "accepted_pass"
    assert e["deployment"]["status"] == "none"


def test_version_change_reopens_and_preserves_history(conn):
    seed.step_add_onprem_evidence(conn)
    seed.step_accept_lab_test(conn)
    seed.step_approve(conn)
    assert ev(conn)["decision"]["state"] == "approved"
    seed.step_upgrade_a17(conn)
    e = ev(conn)
    assert e["decision"]["state"] == "reopened"
    assert e["testing"]["status"] == "not_covering"
    hist = reviews.history(conn, "A17")
    assert len(hist) == 1 and hist[0]["decision"] == "approved"  # prior decision preserved
    assert any(r["action"] == "update" and r["entity"] == "asset"
               for r in conn.execute("SELECT * FROM audit_log"))


# ---- case 2: cloud document signing ----------------------------------------------------------
def test_service_name_alone_is_not_enough(conn):
    assert ev(conn, "A23", "digital_signature")["documentation"]["status"] == "documented_supported"
    e = ev(conn, "A22", "digital_signature")  # same service, standard plan, other region
    assert e["documentation"]["status"] == "unverified"
    f = e["documentation"]["best"]["fields"]
    assert f["plan"]["state"] == "differ" and f["region"]["state"] == "differ"


def test_vendor_change_reopens_only_affected_reviews(conn):
    reviews.record_decision(conn, "A23", "digital_signature", "approved", "Dana (reviewer)", "ok", ["C-SV1-s2"],
                            as_of=AS_OF)
    assert ("A24", "digital_signature") not in engine.affected_by_document(conn, "SV1")
    seed.step_vendor_changes_signvault_offer(conn)
    assert ev(conn, "A23", "digital_signature")["decision"]["state"] == "reopened"
    assert ev(conn, "A24", "digital_signature")["decision"]["state"] == "none"
    assert ev(conn, "A17")["decision"]["state"] == "none"  # unrelated vendor untouched


# ---- human approval boundary -----------------------------------------------------------------
def test_only_designated_reviewers_can_decide(conn):
    seed.step_add_onprem_evidence(conn)
    with pytest.raises(PermissionError):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "Sam (vendor-risk analyst)", "x",
                                ["C-V6B-s4"], as_of=AS_OF)
    with pytest.raises(PermissionError):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "nobody", "x", ["C-V6B-s4"], as_of=AS_OF)


def test_cannot_approve_unverified(conn):
    with pytest.raises(ValueError, match="cannot approve"):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "Dana (reviewer)", "pls", ["C-V8-p3"],
                                as_of=AS_OF)


def test_approval_needs_matching_evidence_and_rationale(conn):
    seed.step_add_onprem_evidence(conn)
    with pytest.raises(ValueError):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "Dana (reviewer)", "", ["C-V6B-s4"], as_of=AS_OF)
    with pytest.raises(ValueError, match="evidence"):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "Dana (reviewer)", "ok", [], as_of=AS_OF)
    with pytest.raises(ValueError, match="do not match"):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "Dana (reviewer)", "ok",
                                ["C-V6B-s4", "C-V8-p3"], as_of=AS_OF)


def test_exception_requires_future_expiry_and_expires(conn):
    reviews.record_decision(conn, "A17", "key_establishment", "exception", "Dana (reviewer)", "business need",
                            ["C-V8-p3"], expires="2027-01-31", as_of=AS_OF)
    assert engine.evaluate(conn, "A17", "key_establishment", AS_OF)["decision"]["state"] == "exception"
    assert engine.evaluate(conn, "A17", "key_establishment", dt.date(2027, 2, 1))["decision"]["state"] == "exception_expired"
    with pytest.raises(ValueError):
        reviews.record_decision(conn, "A17", "key_establishment", "exception", "Dana (reviewer)", "x", ["C-V8-p3"],
                                expires="2026-01-01", as_of=AS_OF)


def test_history_is_append_only_in_practice(conn):
    seed.step_add_onprem_evidence(conn)
    seed.step_approve(conn)
    reviews.record_decision(conn, "A17", "key_establishment", "needs_evidence", "Dana (reviewer)", "need prod test",
                            ["C-V6B-s4"], as_of=AS_OF)
    assert [h["decision"] for h in reviews.history(conn, "A17")] == ["approved", "needs_evidence"]


# ---- other rules -----------------------------------------------------------------------------
def test_stale_evidence_is_not_silently_used(conn):
    seed.step_add_onprem_evidence(conn)
    e = engine.evaluate(conn, "A17", "key_establishment", dt.date(2028, 7, 1))  # 569 days after 2026-12-10, over the 540-day limit
    assert e["documentation"]["status"] == "stale"
    just_inside = engine.evaluate(conn, "A17", "key_establishment", dt.date(2028, 6, 1))  # 539 days
    assert just_inside["documentation"]["status"] == "documented_supported"


def test_summary_has_separate_counts_no_single_score(conn):
    s = engine.summary(conn, AS_OF)
    assert s["denominator_asset_purpose_pairs"] == 6
    assert not any("score" in k for k in s)
    assert {"missing_evidence", "conflicting_evidence", "expired_evidence"} <= set(s)


def test_fts_search_is_injection_safe(conn):
    assert db.search_passages(conn, "ML-KEM key agreement")
    db.search_passages(conn, 'x" OR NEAR( * ')  # FTS operators in input must not raise
    db.search_passages(conn, "")


def test_audit_log_redacts_secrets(conn):
    db.log(conn, "t", "x", "e", "1", {"api_key": "SECRET123", "ok": "visible"})
    row = conn.execute("SELECT detail FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    assert "SECRET123" not in row["detail"] and "visible" in row["detail"]
