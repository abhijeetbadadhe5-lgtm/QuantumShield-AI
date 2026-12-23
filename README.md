# QuantumShield AI

**Does a supplier's post-quantum claim apply to the exact product you run?**

Suppliers say "we support post-quantum cryptography". Your team runs one version, on one deployment model, on one plan,
in one region. QuantumShield compares the two, shows the evidence line by line, and records who decided what. It runs
entirely on your own computer.

![Today page](docs/screenshots/02-today.png)

> The screenshots use fictional suppliers and products (Paynet, SignVault).

## Contents
[How it works](#how-it-works) · [Architecture](#architecture) · [Screenshots](#screenshots) ·
[Quick start](#quick-start) · [Roles](#roles) · [Testing](#testing) · [Limits](#limits)

## How it works

```mermaid
flowchart TD
    A["1. Record what you run<br/>product, version, deployment, plan, region"] --> C
    B["2. Upload the supplier document<br/>quote the exact sentence on its page"] --> C
    C{"3. Compare field by field"}
    C -->|everything matches| D["Supplier documents cover what you run"]
    C -->|something differs or is missing| E["Not confirmed"]
    C -->|too old| F["Out of date"]
    C -->|statements disagree| G["Contradicting"]
    C -->|explicit exclusion matches| H["Supplier says not covered"]
    E --> I["Draft a question for the supplier"]
    I -->|reply arrives| B
    D --> J["4. A reviewer decides and records why"]
    J --> K["Approval stored with its evidence"]
    K -->|system or supplier statement changes| L["Decision reopens"]
    L --> C
```

A mismatch never means "unsupported". It means the evidence does not speak about your exact setup.

Four layers are tracked separately and never merged into one score:

| Layer | Question it answers |
|---|---|
| Supplier documents | Does a written statement cover what we run? |
| Lab test | Has someone tested it? |
| Production check | Is it verified where it actually runs? |
| Human decision | Has a reviewer accepted it, and why? |

### Lifecycle of a decision

```mermaid
stateDiagram-v2
    [*] --> NoDecision
    NoDecision --> Approved: evidence covers the system
    NoDecision --> NeedsEvidence: reviewer asks for more
    NoDecision --> Exception: risk accepted until a date
    NeedsEvidence --> Approved: supplier answers
    Approved --> Reopened: version or statement changes
    Exception --> Expired: end date passes
    Reopened --> Approved: reviewed again
    Expired --> Approved: evidence arrives
```

## Architecture

```mermaid
flowchart LR
    U(["User in a browser<br/>localhost only"]) --> UI

    subgraph APP["QuantumShield (one Python process)"]
        UI["Streamlit UI<br/>app/streamlit_app.py"]
        AUTH["Login and roles<br/>auth.py"]
        subgraph CORE["Deterministic core"]
            EV["Evidence capture<br/>evidence.py, suggest.py, vocab.py"]
            MATCH["Matching rules<br/>matcher.py"]
            ENG["Evaluation<br/>engine.py"]
            REV["Decisions<br/>reviews.py"]
        end
        OUT["Work queue, questions, reports, backups<br/>workqueue.py, followups.py, report.py, backup.py"]
    end

    UI --> AUTH
    UI --> EV
    UI --> REV
    UI --> OUT
    EV --> DB
    ENG --> MATCH
    ENG --> DB
    REV --> ENG
    OUT --> ENG
    EV --> FILES[("Evidence files")]
    DB[("SQLite<br/>hash-chained activity log")]
    UI -. optional wording help .-> LLM["Local model via Ollama<br/>llm.py"]
```

The optional model only rewrites question wording and summarises a page. The matching and decision code never calls it,
and it cannot approve anything.

## Screenshots

| First-run setup | Systems you run |
|---|---|
| ![Setup](docs/screenshots/01-setup.png) | ![Systems](docs/screenshots/03-systems.png) |

**Supplier documents**: record what a page says.

![Supplier documents](docs/screenshots/04-supplier-documents.png)

**Check a claim, before**: the statement is about hosted 8.0, but the system is on-premises 6.2.

![Not confirmed](docs/screenshots/05-check-claim-mismatch.png)

**Check a claim, after** a matching bulletin, an accepted test and an approval.

![Covered](docs/screenshots/07-check-claim-covered.png)

**Recording a decision**

![Decision form](docs/screenshots/06-check-claim-comparison.png)

**Supplier questions**: one ready-to-send question per gap.

![Supplier questions](docs/screenshots/08-supplier-questions.png)

| Reports | Printable management report |
|---|---|
| ![Reports](docs/screenshots/09-reports.png) | ![Management report](docs/screenshots/10-management-report.png) |

## Quick start

**Windows**
1. Install [Python 3.11 or newer](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Put the folder somewhere short, such as `C:\QuantumShield`.
3. Double-click `Start QuantumShield.bat`. The first run installs the components (needs internet once).
4. Create your administrator account at http://localhost:8501. Tick the example-data box to explore.

**Any platform**

```bash
pip install -r requirements.txt
streamlit run app/streamlit_app.py --server.address 127.0.0.1
```

More: [user guide](USER_GUIDE.md) · [sharing with a team](docs/DEPLOYMENT.md) · [build notes](GUIDE.md) ·
[matching decision table](docs/DECISION_TABLE.md)

## Roles

| Role | Can |
|---|---|
| viewer | read |
| owner | also edit systems |
| analyst | also add supplier documents and follow-up tasks |
| reviewer | also record statements, tests and decisions |
| admin | everything, including people and backups |

## Security
- Passwords are salted and hashed with scrypt. Accounts lock after repeated failures and sessions time out.
- The activity log is a hash chain, so edits and deletions in the middle are detected.
- Uploaded supplier text is treated as untrusted and shown as plain text.
- Daily backups, with verification before restore.

## Testing

```bash
python -m pytest -q        # 131 tests, including the UI driven headlessly
python eval/run_eval.py    # 24 synthetic matching cases
```

## Limits
- Built for one team. No single sign-on, multi-factor or TLS: **do not expose it to the internet**.
- No OCR for scanned PDFs.
- Field suggestions are rules, so a person must check them.
- The evaluation cases were written together with the rules. They show the code follows the specification, not how it
  performs on real supplier documents.
- Not built: CycloneDX CBOM import, policy mapping, email sending, backup encryption.
- This tool is not a compliance or security certification.
