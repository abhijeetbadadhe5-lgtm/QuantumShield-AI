<div align="center">

# 🛡️ QuantumShield AI

### A local workspace for checking suppliers' post-quantum cryptography claims against the products you run

**Record systems · Capture evidence · Compare field by field · Review and report**

![Python](https://img.shields.io/badge/Python-3.15-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-FF4B4B?logo=streamlit&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Database-003B57?logo=sqlite&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-Optional-222222?logo=ollama&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-131%20passing-brightgreen)
![Status](https://img.shields.io/badge/Status-Local%20Demo-orange)

**[Overview](#overview) · [Features](#key-features) · [Screenshots](#screenshots) · [Architecture](#architecture) · [Setup](#getting-started) · [Scope](#security-and-scope)**

</div>

---

## Overview

**QuantumShield AI** answers one question: does a supplier's "we support post-quantum cryptography" apply to the exact
product you run? A statement about a hosted version 8.0 says nothing about an on-premises version 6.2.

You record your systems, quote the supplier's sentence from its page, and the app compares version, deployment, edition,
region, plan and required settings. A reviewer then decides, with the evidence attached. The matching is rule-based, so
the same inputs always give the same answer. It runs on your own computer, and all example suppliers and products are
fictional.

## Key features

| Capability | What the platform provides |
| --- | --- |
| 📋 System inventory | Record products, versions, deployment, plan, region, owner and renewal date, or import CSV/JSON. |
| 📄 Evidence capture | Upload a PDF and record a statement only when the quoted sentence appears on that page. |
| 🔎 Claim checking | Compare field by field. A mismatch shows as **Not confirmed**, never as "unsupported". |
| 🧱 Separate evidence layers | Supplier documents, lab tests, production checks and human decisions are never merged into one score. |
| 🔁 Reopened decisions | An approval reopens when the system record or the supplier's statement changes. |
| ✅ Daily to-do list | Expiring exceptions, renewals without evidence, overdue follow-ups and renamed products. |
| ✉️ Supplier questions | A ready-to-send question for each gap. Nothing is sent from the app. |
| 🔐 Access control | Sign-in with scrypt-hashed passwords, lockout, session timeout and five roles. |
| 🧾 Audit and recovery | Hash-chained activity log, daily backups and verified restore. |
| 📊 Reports | Printable management report, plus CSV, JSON and Markdown exports. |
| 🤖 Optional local AI | Ollama can reword questions and summarise a page. It cannot approve anything. |

## Screenshots

Captured from the running project with fictional demo data.

### Today: what needs attention

![QuantumShield Today page with a reopened decision and coverage counts](docs/screenshots/02-today.png)

### Check a claim

| Before: statement covers hosted 8.0 | After: a matching bulletin, test and approval |
| :---: | :---: |
| ![Claim shown as Not confirmed with differing version and deployment](docs/screenshots/05-check-claim-mismatch.png) | ![Claim shown as covered with every field matching](docs/screenshots/07-check-claim-covered.png) |

### Evidence and follow-up

| Systems you run | Supplier documents |
| :---: | :---: |
| ![Systems inventory table](docs/screenshots/03-systems.png) | ![Supplier documents and statement capture](docs/screenshots/04-supplier-documents.png) |

| Recording a decision | Supplier questions |
| :---: | :---: |
| ![Decision form with evidence and reasoning](docs/screenshots/06-check-claim-comparison.png) | ![Drafted supplier question with follow-up owner](docs/screenshots/08-supplier-questions.png) |

| Reports | Printable management report |
| :---: | :---: |
| ![Reports page with downloads](docs/screenshots/09-reports.png) | ![Management report with coverage and gaps](docs/screenshots/10-management-report.png) |

<details>
<summary>First-run setup page</summary>

![First-run setup creating the administrator account](docs/screenshots/01-setup.png)

</details>

## Architecture

### System design

```mermaid
flowchart LR
    U(["Browser on localhost"]) --> UI["Streamlit workspace"]
    UI --> AUTH["Login and roles"]
    UI --> EV["Evidence capture"]
    UI --> REV["Decisions"]
    UI --> OUT["Work queue, questions,<br/>reports, backups"]
    REV --> ENG["Evaluation engine"]
    OUT --> ENG
    ENG --> MATCH["Matching rules"]
    ENG --> DB[("SQLite<br/>hash-chained log")]
    EV --> DB
    EV --> FILES[("Evidence files")]
    UI -.-> LLM["Optional local model<br/>(Ollama)"]
```

### How a claim is checked

```mermaid
flowchart TD
    A["Record what you run"] --> C
    B["Quote the supplier's sentence"] --> C
    C{"Compare field by field"}
    C -->|everything matches| D["Supplier documents cover what you run"]
    C -->|differs or missing| E["Not confirmed"]
    C -->|too old| F["Out of date"]
    C -->|statements disagree| G["Contradicting"]
    C -->|explicit exclusion matches| H["Supplier says not covered"]
    E --> I["Ask the supplier"]
    I -->|reply arrives| B
    D --> J["Reviewer decides and records why"]
    J -->|system or statement changes| K["Decision reopens"]
    K --> C
```

## Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | Streamlit |
| Core logic | Python (rule-based matching and evaluation) |
| Persistence | SQLite with full-text search |
| Documents | pypdf |
| Testing | pytest, Streamlit AppTest |
| Optional AI | Ollama, local only |

## Repository structure

| Path | Purpose |
| --- | --- |
| [app/](app/) | Streamlit user interface |
| [src/qs/](src/qs/) | Matching, evaluation, evidence, sign-in, backups and reports |
| [eval/](eval/) | Synthetic evaluation cases and model benchmark |
| [tests/](tests/) | Unit, scenario and interface tests |
| [docs/](docs/) | Decision table, deployment notes and screenshots |
| [templates/](templates/) | Fictional sample supplier bulletin |

## Getting started

Tested with **Python 3.15 on Windows**. Python 3.11 or newer is expected to work.

```powershell
git clone https://github.com/abhijeetbadadhe5-lgtm/QuantumShield-AI.git
cd QuantumShield-AI
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

Or double-click **`Start QuantumShield.bat`**, which does all of this. Then open
[localhost:8501](http://127.0.0.1:8501) and create your administrator account. Tick the example-data box to explore.

### Demo walkthrough

1. Open **Check a claim** for gateway A17. It shows **Not confirmed**.
2. Open **Guided demo** and apply steps 1 to 3: a matching bulletin, a lab test and an approval.
3. Apply step 4, which upgrades the system to 6.3.
4. Open **Today** to see the decision reopened.

### Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe eval/run_eval.py
```

More: [user guide](USER_GUIDE.md) · [sharing with a team](docs/DEPLOYMENT.md) · [build notes](GUIDE.md) ·
[matching decision table](docs/DECISION_TABLE.md)

## Security and scope

- Built for one team on a trusted machine or network. It has no single sign-on, multi-factor or TLS: **do not expose
  it to the internet**.
- Uploaded supplier text is treated as untrusted and shown as plain text.
- The activity log detects edits and deletions in the middle, but it is not externally immutable.
- Backups are not encrypted. Scanned PDFs are not read (no OCR).
- The evaluation cases were written together with the rules, so they show the code follows the specification, not how
  it performs on real supplier documents.
- This is not a compliance or security certification.
- This repository has no committed LICENSE file; do not assume an open-source license until one is added.

## Author

**Abhijeet Badadhe**  
Cybersecurity student and developer

[GitHub profile](https://github.com/abhijeetbadadhe5-lgtm) · [QuantumShield AI repository](https://github.com/abhijeetbadadhe5-lgtm/QuantumShield-AI)

---

<div align="center"><sub>QuantumShield AI: evidence before assurance for post-quantum migration.</sub></div>
