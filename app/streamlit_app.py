"""QuantumShield AI - check whether a supplier's post-quantum claim applies to the exact product you run.
Everything runs on this computer. Start it with "Start QuantumShield.bat" (Windows) or: streamlit run app/streamlit_app.py
"""
import datetime as dt
import json
import os
import secrets
import sys
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from qs import (auth, backup, db, engine, evidence, exports, followups, llm, matcher, names, report,  # noqa: E402
                reviews, seed, suggest, vocab, workqueue)

DATA = Path(os.environ.get("QS_DATA_DIR") or ROOT / "data")
DB_PATH, EVIDENCE_DIR, BACKUP_DIR = DATA / "quantumshield.db", DATA / "evidence", DATA / "backups"

st.set_page_config(page_title="QuantumShield AI", page_icon="🛡️", layout="wide")
st.markdown("""<style>
.block-container{padding-top:2.2rem;max-width:1180px}
div[data-testid="stMetricValue"]{font-size:1.5rem}
div[data-testid="stMetricValue"] *{white-space:normal !important;overflow:visible !important;line-height:1.25}
.qs-card{border:1px solid rgba(128,128,128,.28);border-radius:10px;padding:14px 18px;margin:6px 0}
.qs-big{font-size:1.25rem;font-weight:600;margin:0}
</style>""", unsafe_allow_html=True)


@st.cache_resource
def get_conn():
    DATA.mkdir(parents=True, exist_ok=True)
    c = db.connect(str(DB_PATH), check_same_thread=False)
    try:
        if not auth.first_run_needed(c):
            backup.auto_backup(c, EVIDENCE_DIR, BACKUP_DIR)
    except OSError:
        pass  # a full disk must not stop the app from opening; the Settings page shows backup status
    return c


conn = get_conn()
SETTING = lambda k, d: db.get_setting(conn, k, d)  # noqa: E731
MAX_AGE = int(SETTING("max_age_days", engine.DEFAULT_MAX_AGE_DAYS))

STATUS = {  # plain-language wording + icon for each documentation status
    "documented_supported": ("✅", "Supplier documents cover what you run"),
    "unverified": ("❓", "Not confirmed"),
    "partial": ("🟡", "Possibly covered, but details are missing"),
    "stale": ("🕓", "Evidence is out of date"),
    "conflicting": ("⚠️", "Supplier documents contradict each other"),
    "documented_unsupported": ("⛔", "The supplier says this is not covered"),
}
PURPOSE_SHORT = {"key_establishment": "Key agreement", "digital_signature": "Digital signatures",
                 "certificate": "Certificates"}
FIELD_LABEL = {"version": "Version", "deployment": "Deployment", "edition": "Edition", "region": "Region",
               "plan": "Plan", "config": "Required settings"}
STATE_ICON = {"agree": "✔ matches", "differ": "✖ different", "unknown": "? not stated"}
DECISION_WORDS = {"none": "No decision yet", "approved": "Approved (documents)", "exception": "Accepted as an exception",
                  "needs_evidence": "More evidence requested", "reopened": "Needs a fresh decision",
                  "exception_expired": "Exception expired"}
TEST_WORDS = {"none": "No test recorded", "accepted_pass": "Passed and accepted", "pass_unaccepted": "Passed, awaiting acceptance",
              "failed": "Failed", "pending": "Planned", "not_covering": "Tested a different version/settings"}


def fmt_pair(aid_purpose):
    a = engine.get_asset(conn, aid_purpose[0])
    return f"{a['name']} ({a['id']}) - {PURPOSE_SHORT.get(aid_purpose[1], aid_purpose[1])}"


# ======================================================================================== sign-in gate
def logout(message=None):
    for k in ("user", "last_seen"):
        st.session_state.pop(k, None)
    if message:
        st.session_state["flash"] = message


def setup_screen():
    st.title("🛡️ Welcome to QuantumShield AI")
    st.write("Let's set things up. This takes a minute and everything stays on this computer.")
    with st.form("setup"):
        org = st.text_input("Your organisation's name (shown on reports)")
        st.markdown("**Create the administrator account**")
        name = st.text_input("Your full name")
        pw = st.text_input("Choose a password", type="password",
                           help=f"At least {auth.MIN_PASSWORD} characters. A short sentence works well.")
        pw2 = st.text_input("Type it again", type="password")
        demo = st.checkbox("Also load fictional example data so I can explore first", value=True,
                           help="Two made-up products. You can remove them later by restoring a backup made before.")
        go = st.form_submit_button("Create account and start", type="primary")
    if go:
        try:
            if pw != pw2:
                raise auth.AuthError("The two passwords are not the same.")
            auth.create_first_admin(conn, name, pw)
            u = auth.get_user(conn, name.strip())
            db.set_setting(conn, "org_name", org.strip() or "Your organisation", u["name"])
            if demo:
                seed.base(conn)
                db.set_setting(conn, "demo_mode", "1", u["name"])
            st.session_state.update(user=u, last_seen=time.time())
            st.rerun()
        except auth.AuthError as ex:
            st.error(str(ex))


def login_screen():
    st.title("🛡️ QuantumShield AI")
    st.caption(SETTING("org_name", ""))
    if st.session_state.get("flash"):
        st.info(st.session_state.pop("flash"))
    with st.form("login"):
        name = st.text_input("Your name")
        pw = st.text_input("Password", type="password")
        go = st.form_submit_button("Sign in", type="primary")
    if go:
        try:
            u = auth.authenticate(conn, name, pw)
            st.session_state.update(user=u, last_seen=time.time())
            st.rerun()
        except auth.AuthError as ex:
            st.error(str(ex))
    st.caption("Forgot your password? Ask your administrator to reset it.")


def must_change_screen(u):
    st.title("Choose your own password")
    st.write("Your administrator gave you a temporary password. Set a private one to continue.")
    with st.form("chg"):
        old = st.text_input("Temporary password", type="password")
        new = st.text_input("New password", type="password")
        new2 = st.text_input("New password again", type="password")
        go = st.form_submit_button("Save and continue", type="primary")
    if go:
        try:
            if new != new2:
                raise auth.AuthError("The two new passwords are not the same.")
            auth.change_password(conn, u["name"], old, new)
            st.session_state["user"] = auth.get_user(conn, u["name"])
            st.rerun()
        except auth.AuthError as ex:
            st.error(str(ex))
    if st.button("Sign out"):
        logout()
        st.rerun()


def gate() -> dict:
    if auth.first_run_needed(conn):
        setup_screen()
        st.stop()
    u = st.session_state.get("user")
    if u:
        limit = int(SETTING("session_minutes", 60)) * 60
        fresh = auth.get_user(conn, u["name"])
        if time.time() - st.session_state.get("last_seen", 0) > limit:
            logout("You were signed out after a period of inactivity.")
            u = None
        elif not fresh or not fresh["active"]:
            logout("Your account is no longer active.")
            u = None
        else:
            st.session_state["user"], st.session_state["last_seen"] = fresh, time.time()
            u = fresh
    if not u:
        login_screen()
        st.stop()
    if u["must_change"]:
        must_change_screen(u)
        st.stop()
    return u


USER = gate()
WHO, ROLE = USER["name"], USER["role"]
CAN = lambda perm: auth.can(ROLE, perm)  # noqa: E731


@st.cache_data(ttl=15)
def model_status():
    return llm.status()


MODEL = model_status()
MODEL_READY = MODEL["running"] and MODEL["model_installed"]

# ======================================================================================== navigation
PAGES = ["Today", "Systems", "Supplier documents", "Check a claim", "Supplier questions", "Reports"]
if CAN("admin"):
    PAGES += ["People", "Settings and backup", "Activity log"]
if SETTING("demo_mode", "0") == "1" and CAN("admin"):
    PAGES += ["Guided demo"]


def goto(page, asset_id=None, purpose=None):
    st.session_state["nav"] = page
    if asset_id:
        st.session_state["focus"] = (asset_id, purpose)


if st.session_state.get("nav") not in PAGES:
    st.session_state["nav"] = "Today"

with st.sidebar:
    st.markdown("### 🛡️ QuantumShield AI")
    st.caption(SETTING("org_name", ""))
    st.radio("Go to", PAGES, key="nav", label_visibility="collapsed")
    st.divider()
    st.write(f"**{WHO}**")
    st.caption(f"Role: {ROLE}")
    with st.expander("My account"):
        with st.form("pw_change"):
            o = st.text_input("Current password", type="password")
            n1 = st.text_input("New password", type="password")
            if st.form_submit_button("Change password"):
                try:
                    auth.change_password(conn, WHO, o, n1)
                    st.success("Password changed.")
                except auth.AuthError as ex:
                    st.error(str(ex))
    if st.button("Sign out"):
        logout()
        st.rerun()
    if len(str(DB_PATH)) > 150:
        st.warning("This program is installed in a very deep folder. Windows may fail to save uploaded files. "
                   "Move the whole folder to something short such as C:\\QuantumShield.")
    if MODEL_READY:
        st.caption("🟢 Local AI helper available (optional)")
    else:
        st.caption("Optional local AI helper: not running. Everything works without it.")
page = st.session_state["nav"]


def need(perm, what):
    if not CAN(perm):
        st.info(f"Your role ({ROLE}) can look at this but not {what}. Ask an administrator if you need that.")
        return False
    return True


# ======================================================================================== Today
if page == "Today":
    first = WHO.split()[0]
    st.title(f"Hello, {first}")
    assets = engine.all_assets(conn)
    if not assets:
        st.markdown('<div class="qs-card"><p class="qs-big">Start by adding the software you run</p>'
                    "<ol><li>Go to <b>Systems</b> and add a product (or import a CSV list).</li>"
                    "<li>Go to <b>Supplier documents</b> and upload the supplier's release note or statement.</li>"
                    "<li>Come back here: this page will tell you what needs your attention.</li></ol></div>",
                    unsafe_allow_html=True)
        st.stop()
    queue = workqueue.build(conn, max_age_days=MAX_AGE)
    st.subheader("What needs your attention")
    if not queue:
        st.success("Nothing needs attention right now.")
    ICON = {1: "🔴", 2: "🟠", 3: "🔵"}
    shown = queue if st.toggle("Show everything", value=False) else queue[:8]
    for i, it in enumerate(shown):
        c1, c2 = st.columns([6, 1])
        c1.markdown(f"{ICON[it['severity']]} **{it['title']}**")
        c1.caption(it["detail"])
        c2.button("Open", key=f"q{i}", on_click=goto, args=(it["where"], it["asset_id"], it["purpose"]))
    if len(queue) > len(shown):
        st.caption(f"{len(queue) - len(shown)} more. Switch on 'Show everything' above.")
    st.divider()
    s = engine.summary(conn, max_age_days=MAX_AGE)
    n = s["denominator_asset_purpose_pairs"]
    st.subheader("Where you stand")
    st.caption(f"Out of {n} combinations of a system and a cryptographic purpose ({s['assets']} systems). Each line "
               "answers a different question, so there is deliberately no single score.")
    c = st.columns(4)
    c[0].metric("Supplier documents cover it", f"{s['documentation_supported']} of {n}")
    c[1].metric("Passed an accepted lab test", f"{s['accepted_lab_test_covering_installed']} of {n}")
    c[2].metric("Verified in production", f"{s['production_verified']} of {n}")
    c[3].metric("Has a current approval", f"{s['human_approved_current']} of {n}")
    c = st.columns(4)
    c[0].metric("Missing or incomplete evidence", f"{s['missing_evidence']} of {n}")
    c[1].metric("Contradicting evidence", f"{s['conflicting_evidence']} of {n}")
    c[2].metric("Out-of-date evidence", f"{s['expired_evidence']} of {n}")
    c[3].metric("Decisions to revisit", f"{s['reopened_reviews']} of {n}")
    with st.expander("How should I read these?"):
        st.write("A supplier's statement can apply to your product without anyone having tested it, and a test is "
                 "not the same as running it in production. These layers are tracked separately so you can see "
                 "exactly what is established and what is not. 'Not confirmed' never means 'not supported': it "
                 "means the evidence does not yet speak about the exact version, deployment, plan and region you run.")

# ======================================================================================== Systems
elif page == "Systems":
    st.title("Systems")
    st.caption("The software and services you run, with the exact versions and settings. This is what supplier "
               "statements are checked against.")
    rows = []
    for e in engine.evaluate_all(conn, max_age_days=MAX_AGE):
        a = e["asset"]
        rows.append({"ID": a["id"], "System": a["name"], "Product": a["product"], "Version": a["version"],
                     "Where it runs": a["deployment"], "Plan": a["plan"], "Region": a["region"], "Owner": a["owner"],
                     "Purpose": PURPOSE_SHORT.get(e["purpose"], e["purpose"]),
                     "Supplier documents": " ".join(STATUS[e["documentation"]["status"]]),
                     "Decision": DECISION_WORDS[e["decision"]["state"]], "Renewal": a["renewal_date"]})
    if rows:
        st.dataframe(rows, hide_index=True)
    else:
        st.info("No systems yet. Add one below or import a list.")
    if need("edit_systems", "change systems"):
        existing = {a["id"]: a for a in engine.all_assets(conn)}
        pick = st.selectbox("Add a new system, or choose one to edit", ["+ New system"] + list(existing),
                            format_func=lambda x: x if x == "+ New system" else f"{existing[x]['name']} ({x})")
        cur = existing.get(pick, {})
        k = pick.replace(" ", "_")
        with st.form("asset_form"):
            c = st.columns(3)
            aid = c[0].text_input("Short ID *", cur.get("id", ""), disabled=bool(cur), key=f"a_id_{k}",
                                  help="Your own reference, e.g. the CMDB number. Cannot be changed later.")
            name = c[1].text_input("What do you call it? *", cur.get("name", ""), key=f"a_nm_{k}")
            owner = c[2].text_input("Who owns it?", cur.get("owner", ""), key=f"a_ow_{k}")
            vendor = c[0].text_input("Supplier *", cur.get("vendor", ""), key=f"a_vn_{k}")
            product = c[1].text_input("Product name *", cur.get("product", ""), key=f"a_pr_{k}")
            version = c[2].text_input("Version you run", cur.get("version", ""), key=f"a_ve_{k}",
                                      help="For example 6.2 or 8.0.1")
            dep_opts = ["", "on_premises", "hosted"]
            deployment = c[0].selectbox("Where does it run?", dep_opts, key=f"a_de_{k}",
                                        index=dep_opts.index(cur.get("deployment", "")) if cur.get("deployment", "") in dep_opts else 0,
                                        format_func=lambda x: {"": "Not recorded", "on_premises": "On our own servers",
                                                               "hosted": "Hosted by the supplier"}[x])
            edition = c[1].text_input("Edition", cur.get("edition", ""), key=f"a_ed_{k}")
            plan = c[2].text_input("Plan or tier", cur.get("plan", ""), key=f"a_pl_{k}")
            region = c[0].text_input("Region", cur.get("region", ""), key=f"a_rg_{k}", help="For example eu-central")
            has_ren = c[1].checkbox("It has a renewal date", value=bool(cur.get("renewal_date")), key=f"a_hr_{k}")
            renewal = c[2].date_input("Renewal date", dt.date.fromisoformat(cur["renewal_date"]) if cur.get("renewal_date")
                                      else dt.date.today() + dt.timedelta(days=365), key=f"a_rn_{k}")
            purposes = st.multiselect("What does it use cryptography for? *", list(vocab.PURPOSES),
                                      default=[p for p in cur.get("purposes", []) if p in vocab.PURPOSES],
                                      format_func=lambda p: vocab.PURPOSES[p], key=f"a_pu_{k}")
            prot = st.text_input("What does it protect? (optional)", cur.get("data_protection", "") or "", key=f"a_dp_{k}")
            ok = st.form_submit_button("Save system", type="primary")
        if ok:
            try:
                for label, val in (("Short ID", aid), ("Name", name), ("Supplier", vendor), ("Product", product)):
                    if not val.strip():
                        raise ValueError(f"{label} is required.")
                if not purposes:
                    raise ValueError("Choose at least one cryptographic purpose.")
                rec = {"id": vocab.clean_text_field(aid, "ID", 30), "name": vocab.clean_text_field(name, "Name"),
                       "vendor": vocab.clean_text_field(vendor, "Supplier"), "product": vocab.clean_text_field(product, "Product"),
                       "version": vocab.clean_text_field(version, "Version", 40), "deployment": deployment,
                       "edition": vocab.clean_text_field(edition, "Edition"), "plan": vocab.clean_text_field(plan, "Plan"),
                       "region": vocab.clean_text_field(region, "Region"), "owner": vocab.clean_text_field(owner, "Owner"),
                       "purposes": purposes, "data_protection": prot, "config": cur.get("config", {}),
                       "renewal_date": str(renewal) if has_ren else None, "snapshot_date": str(dt.date.today()),
                       "source_id": cur.get("source_id") or "manual", "depends_on": cur.get("depends_on", [])}
                db.upsert_asset(conn, rec, WHO)
                if version and matcher.parse_version(version) is None:
                    st.warning("Saved, but I cannot read that version number, so claims about it will go to a person "
                               "to check rather than being matched automatically.")
                else:
                    st.success("Saved." + (" Any earlier decision that depended on the old details now needs a fresh look."
                                           if cur else ""))
            except ValueError as ex:
                st.error(str(ex))
        with st.expander("Import many systems from a CSV or JSON file"):
            st.download_button("Download the CSV template", exports.template_csv(), "systems_template.csv")
            up = st.file_uploader("Choose a file", type=["csv", "json"], key="imp")
            if up and st.button("Check and import"):
                try:
                    r = exports.import_assets(conn, up.getvalue(), up.name.rsplit(".", 1)[-1], WHO)
                    st.success(f"Added {len(r['added'])}, updated {len(r['updated'])}.")
                    if r["missing_fields"]:
                        st.warning(f"{len(r['missing_fields'])} row(s) skipped because required columns were empty: "
                                   + ", ".join(str(m['id']) for m in r['missing_fields']))
                    if r["duplicates_in_file"]:
                        st.warning("Duplicate IDs in the file (only the first was used): " + ", ".join(r["duplicates_in_file"]))
                    if r["unknown_columns"]:
                        st.info("Ignored unknown columns: " + ", ".join(r["unknown_columns"]))
                except ValueError as ex:
                    st.error(str(ex))

# ======================================================================================== Supplier documents
elif page == "Supplier documents":
    st.title("Supplier documents")
    st.caption("Upload a release note, bulletin or statement. Then record exactly what it says, on which page, about "
               "which product, so it can be checked against what you run.")
    docs = [dict(r) for r in conn.execute(
        "SELECT d.id, d.vendor, d.title, d.doc_version AS version, d.doc_date AS dated, d.superseded_by AS replaced_by, "
        "(SELECT COUNT(*) FROM claims c WHERE c.document_id=d.id AND c.withdrawn_by IS NULL) AS statements "
        "FROM documents d ORDER BY d.doc_date DESC")]
    if docs:
        st.dataframe(docs, hide_index=True)
    if need("upload_evidence", "add supplier documents"):
        with st.expander("1. Upload a document", expanded=not docs):
            up = st.file_uploader("PDF or text file (up to 20 MB)", type=["pdf", "txt"], key="evup")
            c = st.columns(3)
            m = {"id": c[0].text_input("Reference for this document", f"D{len(docs) + 1}",
                                       help="A short unique label, e.g. V8 or Bulletin-2026-12"),
                 "vendor": c[1].text_input("Supplier"), "title": c[2].text_input("Title"),
                 "doc_version": c[0].text_input("Document version or revision", help="As printed on the document"),
                 "doc_date": str(c[1].date_input("Date of the document", dt.date.today())),
                 "source": c[2].text_input("Where did you get it?", "supplier document")}
            old = c[0].selectbox("Does it replace an older document?", [""] + [d["id"] for d in docs],
                                 format_func=lambda x: "No" if x == "" else x)
            if st.button("Read and store", disabled=up is None, type="primary"):
                try:
                    r = evidence.ingest(conn, up.getvalue(), up.name, m, EVIDENCE_DIR, WHO, supersedes=old or None)
                    if r["status"] == "duplicate":
                        st.warning(f"This exact file is already stored as {r['document_id']}.")
                    else:
                        st.success(f"Stored {r['units']} {r['unit']}(s).")
                        if r["units_without_text"]:
                            st.warning(f"No readable text on {r['unit']}(s) {r['units_without_text']} (scanned image?). "
                                       "Read those by eye; scanned pages are not converted to text.")
                        if old:
                            st.info(f"Statements from {old} no longer count. Record the new document's statements below.")
                except (ValueError, RuntimeError, PermissionError) as ex:
                    st.error(str(ex))
    if docs and CAN("decide"):
        st.subheader("2. Record what a document says")
        if st.session_state.pop("cf_reset", False):
            for k in [k for k in st.session_state if k.startswith("cf_")]:
                del st.session_state[k]
        did = st.selectbox("Document", [d["id"] for d in docs], key="cf_doc",
                           format_func=lambda x: next(f"{d['id']} - {d['title']} ({d['version']})" for d in docs if d["id"] == x))
        locs = [r["location"] for r in conn.execute("SELECT location FROM passages WHERE document_id=? ORDER BY id", (did,))]
        if not locs:
            st.info("This document has no readable text. Add a text version, or read it by eye and upload a .txt copy.")
        else:
            loc = st.selectbox("Page or section", locs, key="cf_loc")
            ptxt = evidence.passage_text(conn, did, loc)
            st.text_area("What the document says on that page (read-only)", ptxt, height=150, disabled=True,
                         key=f"cf_page_{did}_{loc}")
            if MODEL_READY:
                qq = st.text_input("Optional: ask the local AI helper what this page says about...", key="cf_sq")
                if qq and st.button("Summarise with the AI helper"):
                    with st.spinner("Thinking (this can take a minute on a laptop)..."):
                        sm = llm.summarize_passage(ptxt, qq)
                    db.log(conn, WHO, "ai_summary", "passage", f"{did}/{loc}", {"ok": sm["ok"], "note": sm["reason"]})
                    conn.commit()
                    if sm["ok"]:
                        st.info("AI summary (a convenience, not evidence): " + sm["text"])
                    else:
                        st.warning("No summary shown: " + sm["reason"])
            quote = st.text_area("Copy the exact sentence you are relying on", key="cf_quote",
                                 help="It must appear word for word on that page; this is what makes the record checkable.")
            known = sorted({a["product"] for a in engine.all_assets(conn)})
            if st.button("Suggest the details from this sentence"):
                sg = suggest.suggest_fields(quote, known)
                mapping = {"product": "cf_product", "version_spec": "cf_version", "edition": "cf_edition",
                           "plan": "cf_plan", "region": "cf_region", "deployment": "cf_deploy", "purpose": "cf_purpose"}
                for f, key in mapping.items():
                    if f in sg:
                        st.session_state[key] = sg[f]["value"]
                if "claim_type" in sg:
                    st.session_state["cf_type"] = "no"
                if not any(f in sg for f in mapping):
                    st.info("I could not find anything to suggest. Fill in the details yourself below.")
                for note in sg["notes"]:
                    st.warning(note)
                st.session_state["cf_suggested"] = {f: v["why"] for f, v in sg.items() if f != "notes"}
            if st.session_state.get("cf_suggested"):
                st.caption("Suggested from the sentence (please check each one): " + "; ".join(
                    f"{k.replace('_spec', '')}: {v}" for k, v in st.session_state["cf_suggested"].items()))
            st.markdown("**Which product, and exactly what does it cover?** Leave a box empty if the document does not say.")
            doc_vendor = next(d["vendor"] for d in docs if d["id"] == did)
            c = st.columns(3)
            product = c[0].text_input("Product the sentence is about *", key="cf_product")
            version_rule = c[1].text_input("Versions covered", key="cf_version",
                                           help="6.2  |  6.x  |  >=6.0,<7.0  |  6.2|6.4   (empty = not stated)")
            dep_labels = {"": "Not stated", "on_premises": "On premises / self-hosted", "hosted": "Hosted by the supplier",
                          "any": "Any (the document says so)"}
            deploy = c[2].selectbox("Deployment", list(dep_labels), key="cf_deploy", format_func=dep_labels.get)
            try:
                st.caption("Versions: " + vocab.describe_spec(vocab.validate_version_spec(version_rule)))
                version_ok = True
            except ValueError as ex:
                st.error(str(ex))
                version_ok = False
            c = st.columns(3)
            edition = c[0].text_input("Edition", key="cf_edition")
            plan = c[1].text_input("Plan or tier", key="cf_plan")
            region = c[2].text_input("Region", key="cf_region")
            c = st.columns(2)
            purpose = c[0].selectbox("What is the statement about? *", [""] + list(vocab.PURPOSES), key="cf_purpose",
                                     format_func=lambda x: "Choose..." if x == "" else vocab.PURPOSES[x])
            ctype = c[1].radio("The document says this scope is...", ["yes", "no"], key="cf_type", horizontal=True,
                               format_func=lambda x: "covered / supported" if x == "yes" else "NOT covered / not supported")
            has_end = st.checkbox("The supplier gives an end-of-support date", key="cf_hasend")
            end = st.date_input("Support ends", dt.date.today() + dt.timedelta(days=365), key="cf_end") if has_end else None
            if st.button("Confirm this statement", type="primary", disabled=not version_ok):
                try:
                    if not product.strip() or not purpose or not quote.strip():
                        raise ValueError("Please fill in the sentence, the product and what the statement is about.")
                    cid = evidence.capture_claim(conn, did, loc, quote, {
                        "vendor": doc_vendor, "product": product, "version_spec": version_rule, "deployment": deploy,
                        "edition": edition, "plan": plan, "region": region, "purpose": purpose,
                        "claim_type": "supports" if ctype == "yes" else "excludes",
                        "support_end": str(end) if end else None}, WHO)
                    st.session_state["cf_reset"] = True
                    st.session_state["flash_ok"] = f"Recorded as {cid}, confirmed by {WHO}."
                    st.rerun()
                except (ValueError, PermissionError) as ex:
                    st.error(str(ex))
            if st.session_state.get("flash_ok"):
                st.success(st.session_state.pop("flash_ok"))
        st.subheader("Statements already recorded")
        recs = [dict(r) for r in conn.execute(
            "SELECT id, document_id, location, product, purpose, version_spec AS versions, deployment, plan, region, "
            "claim_type AS type, confirmed_by FROM claims WHERE withdrawn_by IS NULL ORDER BY document_id, id")]
        if recs:
            st.dataframe(recs, hide_index=True)
            with st.expander("I recorded one by mistake"):
                wid = st.selectbox("Statement", [r["id"] for r in recs], key="wd_id")
                why = st.text_input("Why is it being withdrawn?", key="wd_why")
                if st.button("Withdraw it"):
                    try:
                        evidence.withdraw_claim(conn, WHO, wid, why)
                        st.success("Withdrawn. It is kept in the history but no longer counts, and decisions that relied "
                                   "on it have been reopened.")
                        st.rerun()
                    except (ValueError, PermissionError) as ex:
                        st.error(str(ex))
        else:
            st.caption("None yet.")
    elif docs:
        st.info("Only reviewers can record what a document says. You can still read the documents above.")
    with st.expander("Search the text of all stored documents"):
        q = st.text_input("Search for words")
        for r in (db.search_passages(conn, q) if q else []):
            st.caption(f"{r['title']} ({r['doc_version']}), {r['location']}")
            st.text(r["text"])

# ======================================================================================== Check a claim
elif page == "Check a claim":
    st.title("Check a claim")
    pairs = [(a["id"], p) for a in engine.all_assets(conn) for p in a["purposes"]]
    if not pairs:
        st.info("Add a system first (Systems page).")
        st.stop()
    if st.session_state.get("focus") in pairs:
        st.session_state["chk_pick"] = st.session_state.pop("focus")
    sel = st.selectbox("Which system and purpose?", pairs, key="chk_pick", format_func=fmt_pair)
    e = engine.evaluate(conn, *sel, max_age_days=MAX_AGE)
    a, d = e["asset"], e["documentation"]
    icon, words = STATUS[d["status"]]
    st.markdown(f'<div class="qs-card"><p class="qs-big">{icon} {words}</p></div>', unsafe_allow_html=True)
    st.write("; ".join(r[0].upper() + r[1:] for r in d["reasons"]) + ".")
    if d["status"] == "unverified" and d["best"]:
        st.caption("'Not confirmed' does not mean the system is unsupported. It means the supplier's statement is about "
                   "something other than exactly what you run.")
    c = st.columns(4)
    c[0].metric("Supplier documents", {"documented_supported": "Covered", "unverified": "Not confirmed",
                                        "partial": "Partly covered", "stale": "Out of date",
                                        "conflicting": "Contradicting",
                                        "documented_unsupported": "Not covered"}[d["status"]])
    c[1].metric("Lab test", TEST_WORDS[e["testing"]["status"]])
    c[2].metric("Production", TEST_WORDS[e["deployment"]["status"]])
    c[3].metric("Decision", DECISION_WORDS[e["decision"]["state"]])
    if e["decision"]["state"] == "reopened":
        st.warning(e["decision"]["text"])
    if e["testing"]["status"] == "not_covering":
        st.caption("Testing: " + e["testing"]["text"])

    for h in e["name_hints"]:
        with st.container(border=True):
            st.write(f"🔎 Supplier documents name a {h['kind']} **'{h['in_documents']}'**, while your record says "
                     f"**'{h['in_inventory']}'**. If these are the same, link them and the evidence will be matched.")
            if CAN("manage_names") and st.button(f"They are the same {h['kind']}", key=f"al_{h['kind']}_{h['in_documents']}"):
                try:
                    names.add_alias(conn, WHO, h["kind"], h["in_inventory"], h["in_documents"])
                    st.rerun()
                except (ValueError, PermissionError) as ex:
                    st.error(str(ex))

    left, right = st.columns(2)
    with left:
        st.subheader("What you run")
        st.write(f"**{a['name']}** ({a['id']})")
        st.write(f"{a['vendor']} {a['product']} {a['version'] or '(version not recorded)'}")
        st.caption(f"{a['deployment'] or 'deployment not recorded'} · {a['edition'] or 'no edition'} · "
                   f"{a['plan'] or 'no plan'} · {a['region'] or 'no region'} · owner {a['owner'] or '-'}")
    with right:
        st.subheader("What the supplier says")
        b = d["best"]
        if b:
            st.write(f"**{b['doc_title']}** ({b['doc_version']}), {b['location']}")
            st.text(b["excerpt"])
            st.caption(f"Recorded as {b['claim_id']}" + (f" · {b['expired_reason']}" if b["expired"] else ""))
        else:
            st.write("No supplier statement found for this product.")
    if b:
        st.table([{"Detail": FIELD_LABEL[f],
                   "Supplier says": (json.dumps(v["claim"]) if f == "config" and v["claim"] else ("none" if f == "config" else (v["claim"] or "not stated"))),
                   "You run": (json.dumps(v["asset"]) if f == "config" and v["asset"] else ("none" if f == "config" else (v["asset"] or "not recorded"))),
                   "Result": STATE_ICON[v["state"]]} for f, v in b["fields"].items()])
    others = [m for m in e["matches"] if m["relevance"] == "other_purpose"]
    if others:
        st.caption("Statements about a different purpose were not applied: " + ", ".join(m["claim_id"] for m in others))

    st.divider()
    if CAN("decide"):
        t1, t2 = st.tabs(["Record my decision", "Record a test"])
        with t1:
            choices = {"approved": "Approve: the supplier's documents cover this system",
                       "needs_evidence": "Ask for more evidence",
                       "exception": "Accept the risk for now (an exception with an end date)"}
            dec = st.radio("Decision", list(choices), format_func=choices.get, key="dec_choice")
            cand = sorted({m["claim_id"] for m in e["matches"] if m["relevance"] == "relevant"} |
                          {r["id"] for r in conn.execute("SELECT id FROM tests WHERE asset_id=? AND purpose=?", sel)})
            used = st.multiselect("Evidence this decision rests on", cand, default=d["evidence_ids"], key="dec_ev")
            why = st.text_area("Your reasoning (required)", key="dec_why")
            exp = st.date_input("Exception ends on", dt.date.today() + dt.timedelta(days=90), key="dec_exp") if dec == "exception" else None
            if dec == "approved":
                st.caption(reviews.APPROVAL_SCOPE_NOTE)
            if st.button("Save decision", type="primary", key="dec_go"):
                try:
                    reviews.record_decision(conn, a["id"], sel[1], dec, WHO, why, used, str(exp) if exp else None)
                    st.success("Decision recorded.")
                    st.rerun()
                except (ValueError, PermissionError) as ex:
                    st.error(str(ex))
        with t2:
            st.caption("Record a test of this system. It only counts if it covers the version and settings you run now.")
            c = st.columns(3)
            kind = c[0].selectbox("Kind of test", ["lab", "production"], key="t_kind",
                                  format_func=lambda x: "Lab / staging" if x == "lab" else "Production")
            tv = c[1].text_input("Version tested", a["version"] or "", key="t_ver")
            res = c[2].selectbox("Result", ["pass", "fail", "pending"], key="t_res")
            tdate = st.date_input("Test date", dt.date.today(), key="t_date")
            notes = st.text_input("Notes (what was tested, where the evidence is kept)", key="t_notes")
            if st.button("Save test", key="t_go"):
                try:
                    n_t = conn.execute("SELECT COUNT(*) FROM tests").fetchone()[0] + 1
                    reviews.record_test(conn, f"T-{a['id']}-{n_t}", a["id"], sel[1], kind, tv.strip(),
                                        a["config"], res, str(tdate), accepted_by=WHO, notes=notes)
                    st.success("Test recorded and accepted by you.")
                    st.rerun()
                except (ValueError, PermissionError) as ex:
                    st.error(str(ex))
    else:
        st.info("Only reviewers can record decisions and tests.")
    with st.expander("Everything that has been decided about this system"):
        hist = reviews.history(conn, a["id"])
        if hist:
            st.dataframe([{k: h[k] for k in ("decided_at", "purpose", "decision", "reviewer", "rationale",
                                             "evidence_ids", "doc_status", "expires")} for h in hist], hide_index=True)
        else:
            st.caption("Nothing yet.")

# ======================================================================================== Supplier questions
elif page == "Supplier questions":
    st.title("Supplier questions")
    st.caption("Ready-to-send questions for every gap, grouped per supplier. Nothing is sent from here: copy the text "
               "into your own email.")
    groups = followups.build_groups(conn)
    if not groups:
        st.success("No open gaps, so there is nothing to ask.")
    for g in groups:
        with st.expander(f"{g['vendor']} · {PURPOSE_SHORT.get(g['purpose'], g['purpose'])} · {g['gap_label']} "
                         f"({', '.join(g['asset_ids'])})"):
            dk = "draft" + g["group_key"]
            if MODEL_READY and st.button("Rewrite with the local AI helper (optional)", key="m" + g["group_key"]):
                with st.spinner("Asking the local model (can take a minute on a laptop)..."):
                    r = llm.draft_question(g["facts"], g["question"])
                st.session_state[dk] = r
                db.log(conn, WHO, "ai_draft", "followup", g["group_key"],
                       {"model": r["model"], "used": r["source"], "prompt_sha": r["prompt_sha"], "note": r["reason"]})
                conn.commit()
            r = st.session_state.get(dk)
            if r and r["source"] == "model":
                st.info("AI-proposed wording. It was checked for topic, product/version and forbidden claims only. "
                        "Read and edit it before use.")
            elif r:
                st.warning(f"Standard wording used instead: {r['reason']}")
            text = st.text_area("Question (you can edit it)", r["text"] if r else g["question"], height=190,
                                key="t" + g["group_key"] + (r["prompt_sha"] if r else ""))
            if g["earliest_renewal"]:
                st.caption(f"Earliest renewal: {g['earliest_renewal']}")
            if CAN("manage_questions"):
                users = [u["name"] for u in auth.list_users(conn) if u["active"] and u["has_login"]]
                c = st.columns(3)
                owner = c[0].selectbox("Who follows this up?", users, key="o" + g["group_key"],
                                       index=users.index(WHO) if WHO in users else 0)
                nxt = c[1].text_input("Next action", "Send this question to the supplier", key="n" + g["group_key"])
                due = c[2].date_input("Due", dt.date.today() + dt.timedelta(days=14), key="d" + g["group_key"])
                if st.button("Create follow-up task", key="b" + g["group_key"]):
                    followups.create_task(conn, {**g, "question": text}, owner, nxt, str(due), WHO)
                    st.success("Task created.")
    st.subheader("Follow-up tasks")
    tasks = [dict(r) for r in conn.execute(
        "SELECT id, vendor, purpose, asset_ids, owner, next_action, due_date, status FROM tasks ORDER BY due_date")]
    if tasks:
        st.dataframe(tasks, hide_index=True)
        if CAN("manage_questions"):
            c = st.columns([2, 2, 1])
            tid = c[0].selectbox("Task", [t["id"] for t in tasks], key="tk_id")
            stt = c[1].selectbox("Set status", ["open", "sent", "answered", "closed"], key="tk_st")
            if c[2].button("Update", key="tk_go"):
                try:
                    followups.update_task(conn, WHO, tid, status=stt)
                    if stt == "answered":
                        st.info("When the supplier replies, upload their answer under Supplier documents so it counts as "
                                "evidence.")
                    st.rerun()
                except (ValueError, PermissionError) as ex:
                    st.error(str(ex))
    else:
        st.caption("No tasks yet.")

# ======================================================================================== Reports
elif page == "Reports":
    st.title("Reports")
    st.write("A management report you can open in any browser and print to PDF, plus the underlying data.")
    html = report.html_report(conn)
    c = st.columns(4)
    c[0].download_button("Management report (HTML)", html, "pqc_report.html", "text/html", type="primary")
    rows = exports.review_records(conn)
    c[1].download_button("Per-system table (CSV)", exports.to_csv(rows), "review_records.csv", "text/csv")
    c[2].download_button("Everything incl. history (JSON)", exports.full_export(conn), "audit_export.json")
    c[3].download_button("Short summary (Markdown)", exports.management_summary(conn), "management_summary.md")
    st.subheader("Per system")
    st.dataframe(rows, hide_index=True)
    v = db.verify_audit(conn)
    st.caption(("🔒 Activity log chain is intact. " if v["ok"] else "🚨 Activity log chain is BROKEN. ") +
               f"{v['rows']} entries. Log fingerprint: {v['head']}")

# ======================================================================================== People
elif page == "People":
    st.title("People")
    st.caption("Everyone signs in with their own account, and every action is recorded under their name.")
    st.dataframe([{"Name": u["name"], "Role": u["role"], "Active": bool(u["active"]),
                   "Can sign in": bool(u["has_login"]), "Must change password": bool(u["must_change"])}
                  for u in auth.list_users(conn)], hide_index=True)
    with st.expander("What can each role do?"):
        for r_, t_ in auth.ROLE_HELP.items():
            st.write(f"**{r_}**: {t_}")
    st.subheader("Add a person")
    with st.form("newuser"):
        nm = st.text_input("Full name")
        rl = st.selectbox("Role", list(auth.ROLES), index=auth.ROLES.index("owner"))
        if "tmp_pw" not in st.session_state:
            st.session_state["tmp_pw"] = secrets.token_urlsafe(12)
        tp = st.text_input("Temporary password", st.session_state["tmp_pw"],
                           help="They will be asked to choose their own at first sign-in.")
        if st.form_submit_button("Create account", type="primary"):
            try:
                auth.create_user(conn, WHO, nm, rl, tp)
                st.success(f"Created. Give {nm.strip()} this temporary password in person or by phone: {tp}")
                st.session_state.pop("tmp_pw")
            except (auth.AuthError, PermissionError) as ex:
                st.error(str(ex))
    st.subheader("Change an existing person")
    active_users = [u["name"] for u in auth.list_users(conn)]
    who = st.selectbox("Person", active_users, key="pp_who")
    c = st.columns(3)
    new_role = c[0].selectbox("New role", list(auth.ROLES), key="pp_role")
    if c[0].button("Change role"):
        try:
            auth.set_role(conn, WHO, who, new_role)
            st.rerun()
        except (auth.AuthError, PermissionError) as ex:
            st.error(str(ex))
    info = auth.get_user(conn, who)
    if c[1].button("Deactivate" if info["active"] else "Reactivate"):
        try:
            auth.set_active(conn, WHO, who, not info["active"])
            st.rerun()
        except (auth.AuthError, PermissionError) as ex:
            st.error(str(ex))
    rp = c[2].text_input("New temporary password", key="pp_rp", type="password")
    if c[2].button("Reset password"):
        try:
            auth.reset_password(conn, WHO, who, rp)
            st.success("Password reset. They must choose a new one at next sign-in.")
        except (auth.AuthError, PermissionError) as ex:
            st.error(str(ex))

# ======================================================================================== Settings and backup
elif page == "Settings and backup":
    st.title("Settings and backup")
    st.subheader("Settings")
    with st.form("settings"):
        org = st.text_input("Organisation name", SETTING("org_name", ""))
        age = st.number_input("Treat supplier evidence as out of date after (days)", 30, 3650, MAX_AGE)
        sess = st.number_input("Sign people out after (minutes of inactivity)", 5, 1440, int(SETTING("session_minutes", 60)))
        if st.form_submit_button("Save settings"):
            db.set_setting(conn, "org_name", org.strip(), WHO)
            db.set_setting(conn, "max_age_days", int(age), WHO)
            db.set_setting(conn, "session_minutes", int(sess), WHO)
            st.success("Saved.")
            st.rerun()
    st.subheader("Names that mean the same thing")
    st.caption("Supplier documents and your records often spell a product differently. Linked names are treated as one.")
    al = names.list_aliases(conn)
    if al:
        st.dataframe(al, hide_index=True)
    c = st.columns(4)
    kd = c[0].selectbox("Kind", ["product", "vendor"], key="al_kind")
    a1 = c[1].text_input("Name in your records", key="al_a")
    a2 = c[2].text_input("Name in supplier documents", key="al_b")
    if c[3].button("Link the names"):
        try:
            names.add_alias(conn, WHO, kd, a1, a2)
            st.rerun()
        except (ValueError, PermissionError) as ex:
            st.error(str(ex))
    st.subheader("Backups")
    st.caption(f"A backup is made automatically once a day (the latest 14 are kept) in {BACKUP_DIR}. Keep copies "
               "somewhere other than this computer too.")
    if st.button("Make a backup now"):
        z = backup.make_backup(conn, EVIDENCE_DIR, BACKUP_DIR)
        db.log(conn, WHO, "backup", "backup", z.name, {})
        conn.commit()
        st.success(f"Saved {z.name}")
    files = sorted(BACKUP_DIR.glob("qs-*.zip"), reverse=True) if BACKUP_DIR.exists() else []
    if files:
        pick = st.selectbox("Existing backups", files, format_func=lambda p: p.name)
        st.download_button("Download this backup", pick.read_bytes(), pick.name, "application/zip")
        if st.button("Check this backup is intact"):
            v = backup.verify_backup(pick)
            if v["ok"]:
                st.success("Backup is intact.")
            else:
                st.error("; ".join(v["errors"]))
    else:
        st.caption("No backups yet.")
    with st.expander("Restore from a backup (replaces all current data)"):
        st.warning("This replaces everything with the contents of the backup. A safety copy of the current data is "
                   "made first.")
        up = st.file_uploader("Backup file (.zip)", type=["zip"], key="rst")
        sure = st.checkbox("I understand this replaces the current data", key="rst_ok")
        if up and sure and st.button("Verify and restore", type="primary"):
            tmp = DATA / "_incoming.zip"
            tmp.write_bytes(up.getvalue())
            try:
                safety = backup.restore_backup(conn, WHO, tmp, DB_PATH, EVIDENCE_DIR, BACKUP_DIR)
                st.cache_resource.clear()
                logout(f"Restore complete. A safety copy of the previous data is {safety.name}. Please sign in again.")
                st.rerun()
            except (ValueError, PermissionError) as ex:
                st.error(str(ex))
            finally:
                tmp.unlink(missing_ok=True)

# ======================================================================================== Activity log
elif page == "Activity log":
    st.title("Activity log")
    v = db.verify_audit(conn)
    if v["ok"]:
        st.success(f"Integrity check passed: {v['rows']} entries are in an unbroken chain."
                   + (f" ({v['legacy_unchained']} older entries predate the chain.)" if v["legacy_unchained"] else ""))
    else:
        st.error(f"The log has been altered. The chain breaks at entry {v['first_bad_seq']}.")
    st.caption("This detects edits and removals in the middle of the log. It cannot detect the newest entries being "
               "deleted, so reports print the log fingerprint; keep a copy elsewhere.")
    f = st.text_input("Filter (person, action or item)")
    rows = [dict(r) for r in conn.execute(
        "SELECT seq, at, actor, action, entity, entity_id, detail FROM audit_log ORDER BY seq DESC LIMIT 1000")]
    if f:
        rows = [r for r in rows if f.lower() in json.dumps(r).lower()]
    st.dataframe(rows[:300], hide_index=True)

# ======================================================================================== Guided demo
elif page == "Guided demo":
    st.title("Guided demo")
    st.write("Fictional payment gateway A17 runs version 6.2 on your own servers, but the supplier's note covers the "
             "hosted 8.0 release. Apply the steps in order and watch **Check a claim** change.")
    steps = [("1. The supplier publishes a bulletin that covers on-premises 6.2", seed.step_add_onprem_evidence),
             ("2. A lab test of 6.2 is accepted", seed.step_accept_lab_test),
             ("3. The reviewer approves (documents only)", seed.step_approve),
             ("4. You upgrade A17 to 6.3, so the approval must be revisited", seed.step_upgrade_a17),
             ("Case 2: SignVault changes its offer (only dependent reviews reopen)", seed.step_vendor_changes_signvault_offer)]
    for label, fn in steps:
        if st.button(label):
            try:
                fn(conn)
                st.success("Done.")
            except Exception as ex:  # demo helper only
                st.error(f"{type(ex).__name__}: {ex}")
    st.button("Go to Check a claim", on_click=goto, args=("Check a claim", "A17", "key_establishment"))
