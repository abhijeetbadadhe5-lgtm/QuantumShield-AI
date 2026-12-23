"""Drives the real Streamlit UI headlessly: first-run setup, login, every page for every role, and key forms."""
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).parent.parent
APP = str(ROOT / "app" / "streamlit_app.py")
PW = "correct horse battery"
ALL_PAGES = ["Today", "Systems", "Supplier documents", "Check a claim", "Supplier questions", "Reports", "People",
             "Settings and backup", "Activity log", "Guided demo"]


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    import streamlit as st
    st.cache_resource.clear()  # the app caches its DB connection per process; each test needs its own database
    st.cache_data.clear()
    monkeypatch.setenv("QS_DATA_DIR", str(tmp_path / "data"))
    yield tmp_path / "data"
    st.cache_resource.clear()


def fresh():
    at = AppTest.from_file(APP, default_timeout=60)
    return at.run()


def setup(at, demo=True):
    texts = {t.label: t for t in at.text_input}
    texts["Your organisation's name (shown on reports)"].input("Acme Bank")
    texts["Your full name"].input("Alex Admin")
    texts["Choose a password"].input(PW)
    texts["Type it again"].input(PW)
    at.checkbox[0].set_value(demo)
    at.button[0].click()
    return at.run()


def errors(at):
    return [e.value for e in at.exception] + [e.value for e in at.error]


def test_first_run_shows_setup_then_lands_signed_in(data_dir):
    at = fresh()
    assert "Welcome to QuantumShield AI" in at.title[0].value
    at = setup(at)
    assert not at.exception, at.exception
    assert "Hello, Alex" in at.title[0].value


def test_setup_rejects_mismatched_and_weak_passwords(data_dir):
    at = fresh()
    texts = {t.label: t for t in at.text_input}
    texts["Your full name"].input("Alex Admin")
    texts["Choose a password"].input("short")
    texts["Type it again"].input("short")
    at.button[0].click()
    at.run()
    assert any("at least" in e.value for e in at.error)
    at = AppTest.from_file(APP, default_timeout=60).run()
    texts = {t.label: t for t in at.text_input}
    texts["Your full name"].input("Alex Admin")
    texts["Choose a password"].input(PW)
    texts["Type it again"].input(PW + "x")
    at.button[0].click()
    at.run()
    assert any("not the same" in e.value for e in at.error)


def test_wrong_password_is_refused_and_right_one_signs_in(data_dir):
    setup(fresh())
    at = AppTest.from_file(APP, default_timeout=60).run()  # new browser session: must sign in
    assert at.title[0].value == "🛡️ QuantumShield AI" and not at.sidebar.radio
    f = {t.label: t for t in at.text_input}
    f["Your name"].input("Alex Admin")
    f["Password"].input("wrong wrong wrong")
    at.button[0].click()
    at.run()
    assert any("Incorrect name or password" in e.value for e in at.error)
    f = {t.label: t for t in at.text_input}
    f["Your name"].input("Alex Admin")
    f["Password"].input(PW)
    at.button[0].click()
    at.run()
    assert not at.exception and at.sidebar.radio


@pytest.mark.parametrize("page", ALL_PAGES)
def test_every_page_renders_for_admin_with_demo_data(data_dir, page):
    at = setup(fresh())
    at.session_state["nav"] = page
    at.run()
    assert not at.exception, (page, [e.value for e in at.exception])
    assert not [e.value for e in at.error], (page, [e.value for e in at.error])


def test_demo_steps_change_the_screens(data_dir):
    at = setup(fresh())
    at.session_state["nav"] = "Guided demo"
    at.run()
    labels = [b.label for b in at.button]
    next(b for b in at.button if b.label.startswith("1.")).click()
    at.run()
    assert not at.exception
    at.session_state["nav"] = "Check a claim"
    at.session_state["chk_pick"] = ("A17", "key_establishment")
    at.run()
    assert any("cover what you run" in m.value for m in at.markdown), "A17 should now be documented"
    assert labels


def test_empty_database_shows_guidance_not_errors(data_dir):
    at = setup(fresh(), demo=False)
    assert not at.exception
    assert any("Start by adding the software you run" in m.value for m in at.markdown)
    for page in ["Systems", "Supplier documents", "Check a claim", "Supplier questions", "Reports", "Activity log"]:
        at.session_state["nav"] = page
        at.run()
        assert not at.exception, (page, [e.value for e in at.exception])


def test_non_admin_roles_do_not_see_admin_pages_and_cannot_decide(data_dir):
    sys.path.insert(0, str(ROOT / "src"))
    from qs import auth as a, db
    at = setup(fresh())
    c = db.connect(str(data_dir / "quantumshield.db"))
    a.create_user(c, "Alex Admin", "Vic Viewer", "viewer", "lantern marble coffee 7")
    c.close()
    at2 = AppTest.from_file(APP, default_timeout=60).run()
    f = {t.label: t for t in at2.text_input}
    f["Your name"].input("Vic Viewer")
    f["Password"].input("lantern marble coffee 7")
    at2.button[0].click()
    at2.run()
    assert at2.title[0].value.startswith("Choose your own password")  # forced change at first login
    f = {t.label: t for t in at2.text_input}
    f["Temporary password"].input("lantern marble coffee 7")
    f["New password"].input("sunrise glacier pencil 31")
    f["New password again"].input("sunrise glacier pencil 31")
    at2.button[0].click()
    at2.run()
    pages = list(at2.sidebar.radio[0].options)
    assert "People" not in pages and "Settings and backup" not in pages and "Activity log" not in pages
    at2.session_state["nav"] = "Check a claim"
    at2.run()
    assert not at2.exception
    assert any("Only reviewers can record decisions" in i.value for i in at2.info)
    assert not any(b.label == "Save decision" for b in at2.button)


def test_session_times_out(data_dir):
    import time
    at = setup(fresh())
    at.session_state["last_seen"] = time.time() - 3 * 3600
    at.run()
    assert not at.sidebar.radio and any("inactivity" in i.value for i in at.info)


def test_suggest_then_confirm_a_statement_end_to_end(data_dir):
    sys.path.insert(0, str(ROOT / "src"))
    from qs import db
    at = setup(fresh())
    at.session_state["nav"] = "Supplier documents"
    at.run()
    c = db.connect(str(data_dir / "quantumshield.db"))
    doc, loc, text = c.execute("SELECT document_id, location, text FROM passages WHERE text LIKE '%supports%' LIMIT 1").fetchone()
    before = c.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    c.close()
    at.session_state["cf_doc"], at.session_state["cf_loc"] = doc, loc
    at.run()
    sentence = "On-premises 6.2 supports hybrid ML-KEM key agreement."
    at.session_state["cf_quote"] = sentence
    at.run()
    next(b for b in at.button if b.label == "Suggest the details from this sentence").click()
    at.run()
    assert not at.exception
    assert at.session_state["cf_purpose"] == "key_establishment"
    assert at.session_state["cf_deploy"] == "on_premises" and at.session_state["cf_version"] == "6.2"
    # the sentence is not on that page, so confirming must be refused rather than store an unverifiable claim
    at.session_state["cf_product"] = "Paynet Gateway"
    at.run()
    next(b for b in at.button if b.label == "Confirm this statement").click()
    at.run()
    assert any("does not appear" in e.value or "not found" in e.value.lower() or "appear" in e.value for e in at.error), \
        [e.value for e in at.error]
    c = db.connect(str(data_dir / "quantumshield.db"))
    assert c.execute("SELECT COUNT(*) FROM claims").fetchone()[0] == before
