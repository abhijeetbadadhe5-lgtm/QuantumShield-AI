# QuantumShield AI: user guide

QuantumShield answers one question: **does the supplier's post-quantum statement apply to the exact product, version,
deployment, plan and region we actually run?** Everything stays on your computer.
(`GUIDE.md` explains how and why it was built; `docs/DEPLOYMENT.md` covers sharing it with a team.)

## Start it (Windows)
1. Install Python 3.11 or newer from python.org (tick **Add python.exe to PATH**). Once.
2. **Move this folder somewhere short**, for example `C:\QuantumShield`. Windows cannot save files in very deep folders
   (the app shows a warning if the folder is too deep).
3. Double-click **Start QuantumShield.bat**. The first run installs what it needs (about a minute, needs internet once)
   and opens http://localhost:8501. Close the black window to stop the program.
4. The setup screen asks for your organisation, your name and a password. Tick the example-data box if you want to look
   around first.

Other port: set `QS_PORT` first. No browser pop-up: set `QS_NO_BROWSER=1`.

## Daily use
| Page | What it is for |
|---|---|
| **Today** | A short ordered to-do list: decisions to redo, expiring exceptions, renewals with no evidence, overdue tasks, renamed products. Then the coverage numbers. |
| **Systems** | The software you run. Add one with the form, or import a CSV (a template is provided). |
| **Supplier documents** | Upload a PDF. Pick the page, paste the sentence you rely on, press **Suggest the details**, check them, **Confirm**. The sentence must appear on that page word for word. |
| **Check a claim** | Plain-language answer per system and purpose, with a side-by-side comparison. Record a decision or a test here. |
| **Supplier questions** | A ready-to-send question per gap, grouped by supplier, with owner and due date. Nothing is sent from the app. |
| **Reports** | A print-ready management report (HTML, print to PDF), plus CSV/JSON. |
| **People, Settings and backup, Activity log** | Administrators only. |

## What the statuses mean
- **Supplier documents cover what you run**: a recorded statement matches version, deployment, plan, region and settings.
- **Not confirmed**: the statement is about something else (another version or deployment) or leaves a detail out. It does
  **not** mean unsupported.
- **Supplier says this is not covered**: only when a statement says so explicitly and matches what you run.
- **Out of date / contradicting**: old evidence, or two statements that disagree.
- A **decision is reopened** automatically when the system record or the relevant supplier statements change.
- There is deliberately **no single readiness score**. Documents, lab tests, production checks and human approval are
  tracked separately.

## Roles
viewer (read only) · owner (edit systems) · analyst (also add documents and questions) · reviewer (also record
statements, decisions, tests) · admin (everything, people, backups).

## Safety built in
- Passwords: at least 12 characters, stored salted and slow-hashed, five wrong tries lock the account for 15 minutes,
  automatic sign-out after inactivity.
- Activity log: every change, in a hash chain. **Activity log** shows whether it is intact; it detects edits and deletions
  in the middle of the log.
- Daily automatic backup (last 14 kept) and one-click restore that verifies the file first and keeps a safety copy.
- Supplier text is untrusted: shown as plain text, never executed. An instruction hidden in a PDF changes nothing.
- The optional local AI helper (Ollama) only drafts wording. It cannot approve anything and its output is checked.

## Honest limits
- **One team on one network.** A single-process app on SQLite. Not a multi-region service.
- **No single sign-on, no multi-factor.** Do not expose it to the internet.
- **Scanned PDFs are not read** (no OCR). Pages without text are flagged so a person reads them.
- **A person still reads the document.** Suggestions are rule-based and must be checked. The program checks that your
  quote really is on the page; it cannot check that you interpreted it correctly.
- **Backups are not encrypted.** Keep them on an encrypted disk.
- **The audit chain cannot reveal deletion of the newest entries.** Reports print the log fingerprint; keep a copy.
- **Accuracy numbers are the author's, not yours.** `eval/run_eval.py` shows 24/24 on cases written together with the
  rules, so it shows the code follows the specification, nothing more. Try it on your own supplier documents.
- Not built: CycloneDX CBOM import, policy-mapping screen, email sending, OCR.

## Developers
`python -m pytest -q` (131 tests, about 90 seconds) · `python eval/run_eval.py` · `python demo.py` (terminal story).
`tests/test_app.py` drives the real Streamlit app through setup, login, every page and several roles.
