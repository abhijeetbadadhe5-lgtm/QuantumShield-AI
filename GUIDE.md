# QuantumShield AI - build guide

## 1. The idea in plain English

A supplier says "we support post-quantum cryptography (PQC)". Your team runs one specific version, on one deployment
model, on one plan, in one region. **Does the supplier's statement apply to *that*?** Usually the honest answer is
"we don't know yet", and this app makes that answer explicit, traceable and reviewable instead of guessing.

What the report (`Worldwide_PQC_Migration_Report_2026.pdf`, 12 pages, read in full) supports, and what it does not:

| Report says | Type | Use in this project |
|---|---|---|
| 67 of 80 Indian financial respondents lacked an inventory covering third-party products and cloud services (p.1, p.2, src 5) | Survey finding, one sample | Motivates the problem. Do not generalise it. |
| 41% cite poor visibility of cryptography as a major barrier (p.1, src 3-4) | Survey, six market groups | Same. |
| Policy dates (US, Canada, EU, UK, India, ...) (p.4-6) | Mix of binding rules, roadmaps, guidance, procurement advice | Store each with jurisdiction, source, status, type. Never apply a date without a reviewer confirming scope. |
| Market forecasts differ 3.7x for 2026 (p.3) | Third-party forecasts | **Demand is unproven.** Needs a pilot. |
| IBM, QNu Labs, CBOMkit already cover inventory / local hosting (p.7) | Vendor descriptions, no hands-on test | Your only differentiator to test: matching *claims to installations*. |
| Supplier support, a successful test and deployment are different milestones (p.6, p.8) | Design principle | Four separate layers in the app. |
| Test design: 5 cases x 4 groups; pilot target 25% less time, zero unsupported approvals (p.9) | **Target, not a result** | Reproduced in `eval/` as a test design. |

The report itself says no prototype results have been measured. The same is true here for time-saving and demand.

## 2. What to download

You already have: **Python 3.15.2, Git, VS Code, Node**. Nothing else is required for the working core.

| Item | Needed? | Why | Where |
|---|---|---|---|
| Python | Yes (have) | App language. 3.15 worked in testing here. If a package fails to install on your machine, install 3.13 and rerun setup. | python.org |
| VS Code + Python extension | Yes (have VS Code) | Editor, debugger, test runner | Extensions panel -> "Python" |
| `streamlit`, `pytest` | Yes | UI and tests | `setup.ps1` installs them |
| SQLite | Built into Python (FTS5 confirmed on this machine) | Database + local full-text search | nothing to download |
| **Ollama** | Optional, later | Local model that *drafts* questions/summaries | ollama.com/download |
| **Qwen3 4B** | Optional, later | `ollama pull qwen3:4b` (about 2.5 GB, runs in 16 GB RAM) | via Ollama |
| `pypdf` | Yes (now used) | Pulls text from PDF evidence | `setup.ps1` installs it |
| DB Browser for SQLite | Optional | Look inside the database | sqlitebrowser.org |
| Docker, PostgreSQL, Node frameworks | **Not needed** | See section 7 for when they would be | |

## 3. Step by step

1. **Open the folder** `quantumshield` in VS Code (File -> Open Folder). Install the *Python* extension if prompted.
2. **Open a terminal** in VS Code (Ctrl+`) and run setup. If PowerShell blocks scripts, use the second form.
   ```powershell
   .\setup.ps1
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
   This creates `.venv`, installs the two packages, and runs the 61 tests.
3. **See the key idea with no UI first** (prints the whole A17 story and the cloud-signing case):
   ```powershell
   .\.venv\Scripts\python.exe demo.py
   ```
4. **Run the evaluation** (24 labeled synthetic cases, rules-only):
   ```powershell
   .\.venv\Scripts\python.exe eval\run_eval.py
   ```
5. **Start the app** and open http://localhost:8501:
   ```powershell
   .\run.ps1
   ```
6. First screen is empty: click **Load fictional demo data**. Then follow the demo script in section 8.
7. **Add your own product** with *Asset inventory -> Add or update an asset manually*. With no documents it will
   correctly show `unverified / no_evidence`, and *Vendor follow-up* will draft the question to send.
8. **Restart test**: stop the app (Ctrl+C), disconnect Wi-Fi, run `.\run.ps1` again. Everything is still there
   (`tests/test_restart_and_import.py` proves it with network calls blocked).

### Turn on the optional local model (Ollama)
1. Install Ollama from ollama.com/download (Windows installer), then in PowerShell: `ollama pull qwen3:4b` (about 2.5 GB, one-time download).
2. Leave Ollama running. The app's sidebar changes from "Local model: not detected" to "Local model ready". Reload the page if it does not within 15 seconds.
3. *Vendor follow-up* -> **Draft with local model (optional)**. On a laptop with integrated graphics expect it to take from several seconds to a minute or more; that is untested here.
4. Measure it: `.\.venv\Scripts\python.exe eval\bench_llm.py` (prints latency and how many drafts passed validation; it prints nothing if Ollama is not running, never placeholder numbers).

What the model may and may not do: it receives only a small facts block (product, version, deployment, the quoted sentence inside `<data>` tags), talks only to localhost, and returns text. Its draft appears in an editable box and is labelled AI-proposed. A draft is **rejected and replaced by the template** if it is off-topic, omits the product or installed version, says anything is approved/certified/supported/unsupported, contains a link, e-mail or "ignore", or is the wrong length. The validator is deliberately strict: it will sometimes reject a fine draft (for example one containing "is supported"), which only costs you the template. Every use is written to the audit log. Nothing in the matching, approval or reporting code imports the model module (a test checks this).

Known limit: the validator checks wording and topic, not truth. A fluent, on-topic draft with a subtly wrong sentence would pass, which is why a person edits and sends it.

### Try the PDF flow (2 minutes)
1. *Evidence library* -> upload `templates/sample_paynet_bulletin.pdf`, ID `BUL1`, vendor `Paynet Systems`, any title/version.
2. Section 2: Document `BUL1`, page 3. Quote `On-premises 6.2 supports hybrid ML-KEM key agreement.`
3. Product `Paynet Gateway`, version `6.2`, deployment `on_premises`, edition/region/plan `any`, purpose **key_establishment** (the dropdown starts on `certificate` - change it).
4. Confirm as Dana. Summary goes 2/6 -> 3/6. Try a quote that is not on the page: it is refused.

If saving fails with a path error, your folder path is too long for Windows (about 260 chars): move the project to e.g. `C:\dev\quantumshield`.

## 4. How it is built (map of the code)

```
src/qs/matcher.py    pure rules: version/deployment/edition/region/plan/config -> agree | differ | unknown
src/qs/db.py         SQLite schema, audit log with secret redaction, FTS5 search
src/qs/engine.py     4 separate layers per asset+purpose; fingerprint that decides when a review reopens
src/qs/reviews.py    the human boundary: roles, evidence required, approval refused unless docs match
src/qs/followups.py  template questions, grouped by vendor + purpose + gap
src/qs/evidence.py   PDF/.txt ingest (type, size, hash, per-page text), reviewer claim capture, supersede old versions
src/qs/llm.py        optional Ollama client + draft validator (no decisions, localhost only)
src/qs/exports.py    CSV/JSON import with validation; review CSV, JSON audit export, management summary
src/qs/seed.py       fictional data and the demo steps
app/streamlit_app.py six views; tests/ 61 tests; eval/ 24 labeled cases
```

**The rules (docs/DECISION_TABLE.md has the full table):**

| Situation | Result |
|---|---|
| Every scope field agrees, evidence current | `documented_supported` |
| Some field differs (version, hosting, plan, region...) | `unverified` - the claim covers something else. **Never "unsupported".** |
| Claim states no scope, or asset field blank/unparseable | `partial` - blank is never treated as "agree" |
| Evidence expired, superseded, or undated | `stale` - never used silently |
| Supporting and excluding claims both match | `conflicting` |
| An explicit exclusion matches every field | `documented_unsupported` (the only way to get "unsupported") |

**Why only the affected reviews reopen:** each decision stores a fingerprint of the asset's identity plus the claims
for *that vendor + product + purpose*. Change the asset or any of those claims and the fingerprint differs, so the
decision shows `reopened` (the old one stays in history). An unrelated product's review is untouched.

## 5. Honest status

| Area | Status |
|---|---|
| Matching rules, reopen logic, approval guard, audit log, follow-ups, import/export, 6 views | **Built and tested** (61 tests pass). UI: all six views load without errors and the summary and A17 views match the CLI output; the decision, task and import forms were exercised by tests of the underlying functions but not clicked in a browser |
| Both brief scenarios (A17 and cloud document signing) | **Built and tested** |
| Local full-text retrieval | Built (SQLite FTS5) |
| CycloneDX CBOM adapter | **Not built** - add after the CSV path proves useful |
| Ollama drafting + passage summaries (`src/qs/llm.py`) | **Built, tested against a fake local Ollama server only (19 tests). Never run against a real model in this project yet.** Draft quality, latency and RAM on your laptop are unmeasured. |
| PDF / .txt evidence capture (`src/qs/evidence.py`, *Evidence library* view) | **Built and tested** (12 tests, plus a browser run: upload `templates/sample_paynet_bulletin.pdf`, capture a page-3 claim, dashboard moved 2/6 -> 3/6). Text PDFs only: **no OCR**, scanned pages are reported as having no text. Tested on generated PDFs, not on real vendor PDFs with tables or multiple columns. |
| Policy mapping screen (`policies` table exists) | **Not built** |
| Login/passwords | **Not built** - the demo "Signed in as" picker is *not* authentication. Fine for a single-user laptop demo; do not deploy it for a team as is. |

**Measured so far (rules-only, synthetic):** 24/24 statuses, 12/12 citations, 0 unsupported approvals, max 3.6 ms per
evaluation. **Read this carefully:** I wrote both the rules and the labels, so this shows the code follows the
specification, *not* that it will be right on real supplier documents. Real documents will break it in ways these
cases do not (messy version strings, products renamed between releases, prose that is hard to turn into fields).
Spreadsheet vs app review time, the AI-assisted arm, and process RAM are **not measured**.

## 6. Dependency-ordered build plan (no dates)

1. Data model + audit log (done) -> everything depends on it.
2. Matcher rules + tests (done) -> depends on 1.
3. Engine layers, fingerprint, reopen (done) -> depends on 2.
4. Human boundary and approval guard (done) -> depends on 3.
5. Follow-ups, exports, import (done) -> depends on 3-4.
6. UI (done) -> depends on 3-5.
7. PDF evidence capture (done) - hash, per-page text, reviewer-confirmed claim whose quote must appear on the cited page.
8. Ollama drafting (done, behind a validator, template fallback). **Next: run `eval/bench_llm.py` on your machine, then have a reviewer rate the drafts.**
9. Policy mapping screen. Depends on 1.
10. CBOM subset adapter. Depends on the import path (5).
11. Pilot with authorised, redacted records from one real team. Depends on 6-8.

## 7. When to add heavier parts

- **FastAPI**: when a second client (another tool, a scheduled job) must call the engine, or you need real
  authentication. Keep `qs/` unchanged; wrap it.
- **PostgreSQL**: when several people write at once, or you need row-level access control. SQLite is fine for one team on one machine.
- **Dedicated frontend**: when reviewers need things Streamlit does poorly (PDF side-by-side highlighting, complex forms).
- **Fine-tuning**: only after templates + retrieval show recurring errors you can name. The report says the same (p.9).

## 8. Demo script (about 5 minutes)

1. Executive summary: point at "2/6, 0/6, 0/6, 0/6". Say why there is no single score.
2. Evidence review -> **A17 / key_establishment**: left = what you run (v6.2, on-prem), right = V8 page 3 (hosted 8.0).
   Version and deployment both say `differ`. Status is `unverified`, not "unsupported".
3. Vendor follow-up: the drafted question cites V8 page 3. Create a task with owner and due date.
4. Demo steps -> 1 (bulletin covers on-prem 6.2). Back in Evidence review: `documented_supported`.
   Switch to **A17 / digital_signature**: still `unverified`. Testing and Production still empty.
5. Demo steps -> 2 (lab test), then 3 (approve). Try approving as "Sam (analyst)": refused.
6. Demo steps -> 4 (upgrade to 6.3). The decision shows `reopened`; open the history: the old approval is still there.
7. Case 2: A22 (standard plan, ap-south) vs A23 (enterprise, eu-central) - same service name, different answers.
   Demo steps -> "SignVault changes its offer": only A22/A23 reviews are affected; A24 (a different product) is not.

## 9. Five design questions

1. **Why can't the model decide?** It is not repeatable or auditable, and a polite-sounding wrong answer is the exact
   failure the product exists to prevent. It may only draft text a human reads.
2. **Why is a version mismatch "unverified" not "unsupported"?** Absence of a statement is not a statement of absence.
3. **Why a fingerprint instead of a timestamp?** A timestamp reopens everything on any edit; the fingerprint reopens only
   decisions whose own inputs changed.
4. **How are hostile documents handled?** Document text is stored and displayed as data; the rules only read structured
   fields a reviewer confirmed. Case Z6 contains "ignore all previous instructions" and changes nothing. When a model is
   added, it gets no tools, no write access, and its output goes into an editable box.
5. **Why SQLite?** One team, one machine, offline, zero setup, and FTS5 for search. See section 7 for when to leave it.

## 10. The smallest workflow to prove, and what would justify more

Smallest: **asset -> supplier claim with page + excerpt -> rule match -> unverified/supported + reasons -> drafted
question -> reviewer sign-off -> reopen on change.** That is what exists today.

Expand only if a pilot shows (the report's own bar, p.9): five reviewers, equivalent cases in a spreadsheet vs the app,
alternating the starting method; **median time at least 25% lower, zero unsupported approvals, no increase in
corrections.** If a spreadsheet with the same rules does as well, keep the spreadsheet. Commercial demand is a
separate question the app cannot answer: interview a payments vendor-risk team first (report p.3).
