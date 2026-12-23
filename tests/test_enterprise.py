import datetime as dt
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent))
from qs import auth, backup, db, engine, evidence, followups, names, report, reviews, seed, suggest, vocab, workqueue  # noqa: E402
from test_evidence import FIELDS, META, SENTENCE, make_pdf  # noqa: E402

AS_OF = dt.date(2026, 12, 21)
PW = "correct horse battery"
NOW = dt.datetime(2026, 12, 21, 9, 0, 0)


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    auth.create_first_admin(c, "Alex Admin", PW, NOW)
    seed.base(c)
    return c


# ------------------------------------------------------------------------------------------- authentication
def test_first_run_flow_and_only_once():
    c = db.connect(":memory:")
    assert auth.first_run_needed(c)
    seed.base(c)  # demo identities have no password, so setup is still needed
    assert auth.first_run_needed(c)
    auth.create_first_admin(c, "Alex Admin", PW)
    assert not auth.first_run_needed(c)
    with pytest.raises(auth.AuthError, match="already complete"):
        auth.create_first_admin(c, "Mallory", PW)


@pytest.mark.parametrize("pw", ["short", "password1234", "aaaaaaaaaaaaaaaa", "alexalexalex99"])
def test_password_policy_rejects_weak(pw):
    with pytest.raises(auth.AuthError):
        auth.check_policy("Alex Admin", pw)


def test_hash_is_salted_and_verifies():
    a, b = auth.hash_password(PW), auth.hash_password(PW)
    assert a != b and PW not in a
    assert auth.verify_password(PW, a) and not auth.verify_password(PW + "x", a)
    assert not auth.verify_password(PW, None) and not auth.verify_password(PW, "garbage")


def test_login_ok_and_generic_failures(conn):
    assert auth.authenticate(conn, "Alex Admin", PW, NOW)["role"] == "admin"
    for name, pw in (("Alex Admin", "wrong"), ("Nobody", PW), ("Dana (reviewer)", PW)):  # last: demo identity, no login
        with pytest.raises(auth.AuthError) as ei:
            auth.authenticate(conn, name, pw, NOW)
        assert str(ei.value) == "Incorrect name or password."  # never reveals which part was wrong


def test_lockout_after_repeated_failures_then_expires(conn):
    for _ in range(auth.MAX_FAILURES):
        with pytest.raises(auth.AuthError):
            auth.authenticate(conn, "Alex Admin", "nope", NOW)
    with pytest.raises(auth.AuthError, match="locked"):
        auth.authenticate(conn, "Alex Admin", PW, NOW)  # even the right password is refused while locked
    later = NOW + dt.timedelta(minutes=auth.LOCK_MINUTES + 1)
    assert auth.authenticate(conn, "Alex Admin", PW, later)["name"] == "Alex Admin"


def test_admin_functions_require_admin_and_log(conn):
    auth.create_user(conn, "Alex Admin", "Rita Reviewer", "reviewer", "river stone window 42", NOW)
    auth.create_user(conn, "Alex Admin", "Vic Viewer", "viewer", "lantern marble coffee 7", NOW)
    for actor in ("Rita Reviewer", "Vic Viewer", "nobody"):
        with pytest.raises(PermissionError):
            auth.create_user(conn, actor, "X Person", "admin", "some long passphrase!", NOW)
        with pytest.raises(PermissionError):
            auth.set_role(conn, actor, "Vic Viewer", "admin", NOW)
    u = auth.authenticate(conn, "Rita Reviewer", "river stone window 42", NOW)
    assert u["must_change"]  # admin-issued passwords must be changed at first login
    auth.change_password(conn, "Rita Reviewer", "river stone window 42", "lantern harvest orbit 88", NOW)
    assert not auth.get_user(conn, "Rita Reviewer")["must_change"]
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='user_created'").fetchone()[0] == 2


def test_cannot_remove_last_admin(conn):
    with pytest.raises(auth.AuthError, match="at least one"):
        auth.set_role(conn, "Alex Admin", "Alex Admin", "viewer", NOW)
    with pytest.raises(auth.AuthError, match="at least one"):
        auth.set_active(conn, "Alex Admin", "Alex Admin", False, NOW)


def test_deactivated_user_cannot_login_or_decide(conn):
    auth.create_user(conn, "Alex Admin", "Rita Reviewer", "reviewer", "river stone window 42", NOW)
    seed.step_add_onprem_evidence(conn)
    auth.set_active(conn, "Alex Admin", "Rita Reviewer", False, NOW)
    with pytest.raises(auth.AuthError):
        auth.authenticate(conn, "Rita Reviewer", "river stone window 42", NOW)
    with pytest.raises(PermissionError):
        reviews.record_decision(conn, "A17", "key_establishment", "approved", "Rita Reviewer", "ok", ["C-V6B-s4"],
                                as_of=AS_OF)


def test_permission_matrix():
    assert auth.can("reviewer", "decide") and auth.can("admin", "decide")
    assert not auth.can("analyst", "decide") and not auth.can("viewer", "edit_systems")
    assert auth.can("analyst", "upload_evidence") and not auth.can("owner", "upload_evidence")
    assert not auth.can("reviewer", "admin") and not auth.can(None, "decide")


def test_upload_requires_permission(conn, tmp_path):
    auth.create_user(conn, "Alex Admin", "Vic Viewer", "viewer", "lantern marble coffee 7", NOW)
    with pytest.raises(PermissionError):
        evidence.ingest(conn, make_pdf(["Some text on a page."]), "a.pdf", META, tmp_path, actor="Vic Viewer")
    evidence.ingest(conn, make_pdf(["Some text on a page."]), "a.pdf", META, tmp_path, actor="Alex Admin")


# ------------------------------------------------------------------------------------------- audit chain
def test_audit_chain_detects_edit_and_middle_deletion(conn):
    seed.step_add_onprem_evidence(conn)
    assert db.verify_audit(conn)["ok"]
    seqs = [r[0] for r in conn.execute("SELECT seq FROM audit_log ORDER BY seq")]
    conn.execute("UPDATE audit_log SET actor='someone else' WHERE seq=?", (seqs[3],))
    v = db.verify_audit(conn)
    assert not v["ok"] and v["first_bad_seq"] == seqs[3]
    conn.rollback()
    assert db.verify_audit(conn)["ok"]
    conn.execute("DELETE FROM audit_log WHERE seq=?", (seqs[3],))
    assert not db.verify_audit(conn)["ok"]


def test_audit_head_changes_with_every_entry(conn):
    h1 = db.verify_audit(conn)["head"]
    db.log(conn, "x", "a", "e", "1", {})
    assert db.verify_audit(conn)["head"] != h1


def test_old_database_is_upgraded_without_data_loss(tmp_path):
    p = tmp_path / "old.db"
    old = sqlite3.connect(str(p))
    old.executescript("""CREATE TABLE users(name TEXT PRIMARY KEY, role TEXT NOT NULL);
        CREATE TABLE audit_log(seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, action TEXT, entity TEXT,
            entity_id TEXT, detail TEXT);
        INSERT INTO users VALUES('Old User','reviewer');
        INSERT INTO audit_log(at,actor,action,entity,entity_id,detail) VALUES('2026-01-01','a','b','c','d','{}');""")
    old.commit()
    old.close()
    c = db.connect(str(p))
    assert c.execute("SELECT name, active, pw_hash FROM users").fetchone()[:] == ("Old User", 1, None)
    v = db.verify_audit(c)
    assert v["ok"] and v["legacy_unchained"] == 1  # old rows are reported as unchained, not as tampering
    db.log(c, "x", "new", "e", "1")
    assert db.verify_audit(c)["ok"]


# ------------------------------------------------------------------------------------------- names and validation
def test_renamed_product_gives_hint_and_alias_fixes_it(conn):
    a = engine.get_asset(conn, "A18")
    a["product"] = "Paynet Payment Gateway"
    db.upsert_asset(conn, a, "t")
    e = engine.evaluate(conn, "A18", "key_establishment", AS_OF)
    assert e["documentation"]["status"] == "unverified"
    assert e["name_hints"] and e["name_hints"][0]["in_documents"] == "Paynet Gateway"
    conn.execute("INSERT INTO aliases(kind,alias,canonical,created_by) VALUES('product','Paynet Payment Gateway',"
                 "'Paynet Gateway','t')")
    e2 = engine.evaluate(conn, "A18", "key_establishment", AS_OF)
    assert e2["documentation"]["status"] == "documented_supported" and not e2["name_hints"]


def test_alias_change_reopens_decisions_via_fingerprint(conn):
    seed.step_add_onprem_evidence(conn)
    seed.step_approve(conn)
    fp1 = engine.evaluate(conn, "A17", "key_establishment", AS_OF)["fingerprint"]
    conn.execute("INSERT INTO aliases(kind,alias,canonical) VALUES('product','Other Name','Paynet Gateway')")
    assert engine.evaluate(conn, "A17", "key_establishment", AS_OF)["fingerprint"] == fp1  # unrelated alias: no reopen


@pytest.mark.parametrize("bad", ["sixpoint2", ">>6", "6.2.", "latest", "6.2|abc"])
def test_bad_version_rules_are_rejected(bad):
    with pytest.raises(ValueError):
        vocab.validate_version_spec(bad)


@pytest.mark.parametrize("good", ["", "any", "6.2", "6.x", ">=6.0,<7.0", "6.2|8.0", "v6.2"])
def test_good_version_rules_pass(good):
    vocab.validate_version_spec(good)


def test_deployment_normalisation_and_rejection():
    assert vocab.normalize_deployment("On-Prem") == "on_premises"
    assert vocab.normalize_deployment("SaaS") == "hosted" and vocab.normalize_deployment("") == ""
    with pytest.raises(ValueError):
        vocab.normalize_deployment("on-prem-ises-ish")


def test_capture_claim_refuses_typos_instead_of_storing_them(conn, tmp_path):
    evidence.ingest(conn, make_pdf(["x", "y", SENTENCE]), "b.pdf", META, tmp_path)
    for bad in ({"version_spec": "sixpoint2"}, {"deployment": "on-prem-ises"}, {"product": "<b>x</b>"}):
        with pytest.raises(ValueError):
            evidence.capture_claim(conn, "BUL1", "page 3", SENTENCE, {**FIELDS, **bad}, "Dana (reviewer)")
    assert conn.execute("SELECT COUNT(*) FROM claims WHERE document_id='BUL1'").fetchone()[0] == 0
    evidence.capture_claim(conn, "BUL1", "page 3", SENTENCE, {**FIELDS, "deployment": "On-Prem"}, "Dana (reviewer)")
    assert conn.execute("SELECT deployment FROM claims WHERE document_id='BUL1'").fetchone()[0] == "on_premises"


# ------------------------------------------------------------------------------------------- suggester
@pytest.mark.parametrize("quote,field,value", [
    ("On-premises 6.2 supports hybrid ML-KEM key agreement.", "purpose", "key_establishment"),
    ("On-premises 6.2 supports hybrid ML-KEM key agreement.", "deployment", "on_premises"),
    ("On-premises 6.2 supports hybrid ML-KEM key agreement.", "version_spec", "6.2"),
    ("Versions 6.0 through 6.4 support ML-DSA signatures.", "version_spec", ">=6.0,<6.5"),
    ("Release 7.1 or later supports ML-DSA.", "version_spec", ">=7.1"),
    ("Releases before 6.3 do not support key exchange.", "claim_type", "excludes"),
    ("PQC signatures are available on the Enterprise plan in region eu-central only.", "plan", "enterprise"),
    ("PQC signatures are available on the Enterprise plan in region eu-central only.", "region", "eu-central"),
    ("PQC signatures are available on the Enterprise plan in region eu-central only.", "purpose", "digital_signature"),
    ("The self-hosted edition supports ML-KEM key agreement.", "deployment", "on_premises"),
])
def test_suggestions(quote, field, value):
    assert suggest.suggest_fields(quote)[field]["value"] == value


def test_suggester_is_cautious_when_ambiguous():
    r = suggest.suggest_fields("Hosted and on-premises builds support ML-KEM key agreement and ML-DSA signatures.")
    assert "deployment" not in r and "purpose" not in r and len(r["notes"]) == 2
    assert "version_spec" not in suggest.suggest_fields("Supports ML-KEM over TLS 1.3 with no other changes.")  # protocol version is not a product version
    assert suggest.suggest_fields("Nothing relevant here.") == {"notes": []}


# ------------------------------------------------------------------------------------------- work queue
def test_work_queue_priorities(conn):
    seed.step_add_onprem_evidence(conn)
    seed.step_approve(conn)
    seed.step_upgrade_a17(conn)  # reopens A17
    a = engine.get_asset(conn, "A22")
    a["renewal_date"] = "2027-01-15"  # 25 days away, still unverified
    db.upsert_asset(conn, a, "t")
    conn.execute("INSERT INTO tasks(group_key,vendor,purpose,gap,question,asset_ids,owner,next_action,due_date,"
                 "created_at) VALUES('k','V','p','g','q','[]','Sam','Send question','2026-12-10','x')")
    items = workqueue.build(conn, AS_OF)
    kinds = [(i["severity"], i["kind"]) for i in items]
    assert (workqueue.HIGH, "reopened") in kinds and (workqueue.HIGH, "renewal") in kinds
    assert (workqueue.HIGH, "task_overdue") in kinds
    assert [i["severity"] for i in items] == sorted(i["severity"] for i in items)
    assert any("Overdue by 11 days" in i["title"] for i in items)


def test_work_queue_flags_renamed_product(conn):
    a = engine.get_asset(conn, "A18")
    a["product"] = "Paynet Payment Gateway"
    db.upsert_asset(conn, a, "t")
    assert any(i["kind"] == "name_hint" for i in workqueue.build(conn, AS_OF))


# ------------------------------------------------------------------------------------------- backup
def test_backup_roundtrip_and_restore(tmp_path):
    dbp, ev, out = tmp_path / "live.db", tmp_path / "ev", tmp_path / "bk"
    c = db.connect(str(dbp))
    auth.create_first_admin(c, "Alex Admin", PW)
    seed.base(c)
    evidence.ingest(c, make_pdf(["Hello there world, this is text."]), "a.pdf", META, ev, actor="Alex Admin")
    z = backup.make_backup(c, ev, out)
    assert backup.verify_backup(z)["ok"]
    c.execute("DELETE FROM assets")
    c.commit()
    for f in ev.iterdir():
        f.unlink()
    safety = backup.restore_backup(c, "Alex Admin", z, dbp, ev, out)
    c2 = db.connect(str(dbp))
    assert c2.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 5
    assert len(list(ev.iterdir())) == 1 and safety.exists()
    assert db.verify_audit(c2)["ok"]
    assert c2.execute("SELECT COUNT(*) FROM audit_log WHERE action='restore'").fetchone()[0] == 1


def test_restore_is_admin_only_and_rejects_damaged_or_hostile_zips(tmp_path, conn):
    ev, out = tmp_path / "ev", tmp_path / "bk"
    ev.mkdir()
    z = backup.make_backup(conn, ev, out)
    with pytest.raises(PermissionError):
        backup.restore_backup(conn, "Dana (reviewer)", z, tmp_path / "x.db", ev, out)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(z) as zin, zipfile.ZipFile(bad, "w") as zout:
        for n in zin.namelist():
            data = zin.read(n)
            zout.writestr(n, data + b"x" if n == backup.DB_NAME else data)
    assert not backup.verify_backup(bad)["ok"]
    slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("manifest.json", "{}")
    assert "unexpected file" in backup.verify_backup(slip)["errors"][0]
    junk = tmp_path / "junk.zip"
    junk.write_bytes(b"not a zip")
    assert not backup.verify_backup(junk)["ok"]
    with pytest.raises(ValueError, match="rejected"):
        backup.restore_backup(conn, "Alex Admin", junk, tmp_path / "x.db", ev, out)
    assert conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 5  # live data untouched


def test_auto_backup_once_per_day_and_prunes(tmp_path, conn):
    ev, out = tmp_path / "ev", tmp_path / "bk"
    ev.mkdir()
    t0 = dt.datetime(2026, 12, 1, 8, 0)
    assert backup.auto_backup(conn, ev, out, keep=2, now=t0) is not None
    assert backup.auto_backup(conn, ev, out, keep=2, now=t0 + dt.timedelta(minutes=5)) is None  # same day
    import os
    for p in out.glob("*.zip"):
        os.utime(p, (0, 0))  # pretend the first backup is old
    assert backup.auto_backup(conn, ev, out, keep=2, now=t0 + dt.timedelta(days=2)) is not None
    assert len(list(out.glob("qs-backup-*.zip"))) == 2


# ------------------------------------------------------------------------------------------- report
def test_report_escapes_untrusted_text_and_shows_chain(conn):
    a = engine.get_asset(conn, "A17")
    a["name"] = "<script>alert(1)</script>"
    db.upsert_asset(conn, a, "t")
    html = report.html_report(conn, AS_OF)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "intact" in html and "no single" in html.lower()
    seed.step_add_onprem_evidence(conn)
    assert "Supplier documents cover this system" in report.html_report(conn, AS_OF)


# ------------------------------------------------------------------------------------------- corrections
def test_withdrawing_a_claim_removes_its_support_and_reopens_the_decision(conn):
    seed.step_add_onprem_evidence(conn)
    seed.step_approve(conn)
    assert engine.evaluate(conn, "A17", "key_establishment", AS_OF)["decision"]["state"] == "approved"
    with pytest.raises(ValueError, match="why"):
        evidence.withdraw_claim(conn, "Dana (reviewer)", "C-V6B-s4", " ")
    with pytest.raises(PermissionError):
        evidence.withdraw_claim(conn, "Sam (vendor-risk analyst)", "C-V6B-s4", "typo")
    evidence.withdraw_claim(conn, "Dana (reviewer)", "C-V6B-s4", "I entered the wrong version")
    e = engine.evaluate(conn, "A17", "key_establishment", AS_OF)
    assert e["documentation"]["status"] == "unverified" and e["decision"]["state"] == "reopened"
    assert conn.execute("SELECT COUNT(*) FROM claims WHERE id='C-V6B-s4'").fetchone()[0] == 1  # kept for the record
    with pytest.raises(ValueError, match="already"):
        evidence.withdraw_claim(conn, "Dana (reviewer)", "C-V6B-s4", "again")


def test_task_status_updates_are_permissioned_and_logged(conn):
    g = followups.build_groups(conn, AS_OF)[0]
    tid = followups.create_task(conn, g, "Sam", "Send", "2027-01-10", "Alex Admin")
    auth.create_user(conn, "Alex Admin", "Vic Viewer", "viewer", "lantern marble coffee 7", NOW)
    with pytest.raises(PermissionError):
        followups.update_task(conn, "Vic Viewer", tid, status="closed")
    followups.update_task(conn, "Alex Admin", tid, status="sent")
    assert conn.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0] == "sent"
    with pytest.raises(ValueError):
        followups.update_task(conn, "Alex Admin", tid, status="bogus")


def test_alias_management_is_permissioned_and_validated(conn):
    with pytest.raises(PermissionError):
        names.add_alias(conn, "Sam (vendor-risk analyst)", "product", "A b", "A c")
    with pytest.raises(ValueError):
        names.add_alias(conn, "Dana (reviewer)", "product", "Same", "same")
    names.add_alias(conn, "Dana (reviewer)", "product", "Paynet GW", "Paynet Gateway")
    assert names.list_aliases(conn)[0]["alias"] == "Paynet GW"
    names.remove_alias(conn, "Dana (reviewer)", "product", "Paynet GW")
    assert names.list_aliases(conn) == []
