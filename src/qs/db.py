"""SQLite schema and small helpers. Everything is local; there is no network code here."""
from __future__ import annotations

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    name TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('viewer','owner','analyst','reviewer','admin')),
    pw_hash TEXT, active INTEGER NOT NULL DEFAULT 1, failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT, must_change INTEGER NOT NULL DEFAULT 0, created_at TEXT);

CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);

-- the same product or vendor can be named differently in a CMDB and in a release note
CREATE TABLE IF NOT EXISTS aliases(
    kind TEXT NOT NULL CHECK(kind IN ('vendor','product')), alias TEXT NOT NULL, canonical TEXT NOT NULL,
    created_by TEXT, PRIMARY KEY(kind, alias));

CREATE TABLE IF NOT EXISTS assets(
    id TEXT PRIMARY KEY, source_id TEXT, name TEXT NOT NULL,
    vendor TEXT, product TEXT, edition TEXT, version TEXT, deployment TEXT, region TEXT, plan TEXT,
    owner TEXT, config TEXT DEFAULT '{}', purposes TEXT DEFAULT '[]',
    data_protection TEXT, depends_on TEXT DEFAULT '[]', renewal_date TEXT, snapshot_date TEXT);

CREATE TABLE IF NOT EXISTS documents(
    id TEXT PRIMARY KEY, vendor TEXT, title TEXT, doc_version TEXT, source TEXT, doc_date TEXT,
    path TEXT, sha256 TEXT, superseded_by TEXT);

CREATE TABLE IF NOT EXISTS claims(
    id TEXT PRIMARY KEY, document_id TEXT REFERENCES documents(id),
    location TEXT, excerpt TEXT, vendor TEXT, product TEXT, edition TEXT, version_spec TEXT,
    deployment TEXT, purpose TEXT, region TEXT, plan TEXT, required_config TEXT DEFAULT '{}',
    claim_type TEXT NOT NULL DEFAULT 'supports' CHECK(claim_type IN ('supports','excludes')),
    effective_date TEXT, support_end TEXT, confirmed_by TEXT, confirmed_on TEXT);

CREATE TABLE IF NOT EXISTS passages(
    id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT REFERENCES documents(id),
    location TEXT, text TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(text, content='passages', content_rowid='id');

CREATE TABLE IF NOT EXISTS tests(
    id TEXT PRIMARY KEY, asset_id TEXT REFERENCES assets(id), purpose TEXT,
    kind TEXT NOT NULL CHECK(kind IN ('lab','production')),
    tested_version TEXT, tested_config TEXT DEFAULT '{}', result TEXT CHECK(result IN ('pass','fail','pending')),
    test_date TEXT, accepted_by TEXT, notes TEXT);

-- append-only: a decision is never edited or deleted; a new row supersedes it
CREATE TABLE IF NOT EXISTS review_history(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT, purpose TEXT,
    decision TEXT CHECK(decision IN ('approved','exception','needs_evidence')),
    reviewer TEXT, rationale TEXT, evidence_ids TEXT, scope_note TEXT,
    doc_status TEXT, fingerprint TEXT, expires TEXT, decided_at TEXT);

CREATE TABLE IF NOT EXISTS tasks(
    id INTEGER PRIMARY KEY AUTOINCREMENT, group_key TEXT, vendor TEXT, purpose TEXT, gap TEXT,
    question TEXT, asset_ids TEXT, owner TEXT, next_action TEXT, due_date TEXT,
    status TEXT DEFAULT 'open' CHECK(status IN ('open','sent','answered','closed')), created_at TEXT);

CREATE TABLE IF NOT EXISTS policies(
    id TEXT PRIMARY KEY, name TEXT, jurisdiction TEXT, sector TEXT, source TEXT, status TEXT,
    effective_date TEXT, kind TEXT, applicability_confirmed_by TEXT);

CREATE TABLE IF NOT EXISTS audit_log(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, action TEXT, entity TEXT,
    entity_id TEXT, detail TEXT, prev_hash TEXT, row_hash TEXT);
"""

SCHEMA_VERSION = 2
# Columns added after the first release. Applied to databases created by older versions.
ADDED_COLUMNS = [("users", "pw_hash", "TEXT"), ("users", "active", "INTEGER NOT NULL DEFAULT 1"),
                 ("users", "failed_attempts", "INTEGER NOT NULL DEFAULT 0"), ("users", "locked_until", "TEXT"),
                 ("users", "must_change", "INTEGER NOT NULL DEFAULT 0"), ("users", "created_at", "TEXT"),
                 ("audit_log", "prev_hash", "TEXT"), ("audit_log", "row_hash", "TEXT"),
                 ("claims", "withdrawn_by", "TEXT"), ("claims", "withdrawn_reason", "TEXT")]

SECRET_KEYS = ("password", "token", "secret", "api_key", "apikey", "authorization")


def connect(path: str = ":memory:", check_same_thread: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn


def migrate(conn) -> int:
    """Bring an older database up to date without losing data. Safe to run on every start."""
    for table, col, decl in ADDED_COLUMNS:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    conn.commit()
    return SCHEMA_VERSION


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value, actor="system"):
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(value)))
    log(conn, actor, "setting", "settings", key, {"value": str(value)})
    conn.commit()


def redact(detail):
    """Mask anything that looks like a secret before it reaches the audit log."""
    if isinstance(detail, dict):
        return {k: ("***" if any(s in k.lower() for s in SECRET_KEYS) else redact(v)) for k, v in detail.items()}
    if isinstance(detail, list):
        return [redact(x) for x in detail]
    return detail


def _chain(*parts) -> str:
    import hashlib
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def log(conn, actor, action, entity, entity_id, detail=None, now=None):
    """Append to the audit log. Each row stores a hash of the previous row, so editing or deleting a row in the
    middle of the log is detectable with verify_audit()."""
    import datetime as dt
    at = (now or dt.datetime.now()).isoformat(timespec="seconds")
    d = json.dumps(redact(detail or {}), default=str, sort_keys=True)
    last = conn.execute("SELECT row_hash FROM audit_log WHERE row_hash IS NOT NULL ORDER BY seq DESC LIMIT 1").fetchone()
    prev = last[0] if last else "GENESIS"
    h = _chain(prev, at, str(actor), action, entity, str(entity_id), d)
    conn.execute("INSERT INTO audit_log(at,actor,action,entity,entity_id,detail,prev_hash,row_hash) "
                 "VALUES(?,?,?,?,?,?,?,?)", (at, str(actor), action, entity, str(entity_id), d, prev, h))


def verify_audit(conn) -> dict:
    """Walk the chain. ok=False means a row was altered, removed from the middle, or inserted without a hash.
    Limit: deleting the most recent rows cannot be detected from inside the database; record `head` somewhere
    else (it is printed on every report) to catch that."""
    prev, bad, chained, legacy = "GENESIS", None, 0, 0
    for r in conn.execute("SELECT * FROM audit_log ORDER BY seq"):
        if r["row_hash"] is None:
            if chained:
                bad = bad or r["seq"]
            legacy += 1
            continue
        want = _chain(r["prev_hash"] or "", r["at"], r["actor"], r["action"], r["entity"], r["entity_id"], r["detail"])
        if r["prev_hash"] != prev or r["row_hash"] != want:
            bad = bad or r["seq"]
        prev = r["row_hash"]
        chained += 1
    return {"ok": bad is None, "first_bad_seq": bad, "rows": chained + legacy, "chained": chained,
            "legacy_unchained": legacy, "head": prev if chained else None}


def jload(text, default):
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def asset_dict(row) -> dict:
    d = dict(row)
    d["config"] = jload(d.get("config"), {})
    d["purposes"] = jload(d.get("purposes"), [])
    d["depends_on"] = jload(d.get("depends_on"), [])
    return d


def claim_dict(row) -> dict:
    d = dict(row)
    d["required_config"] = jload(d.get("required_config"), {})
    return d


# ---- writes that must leave an audit trail -------------------------------------------------

ASSET_COLS = ["source_id", "name", "vendor", "product", "edition", "version", "deployment", "region", "plan",
              "owner", "config", "purposes", "data_protection", "depends_on", "renewal_date", "snapshot_date"]


def upsert_asset(conn, asset: dict, actor="system", now=None):
    row = {c: asset.get(c) for c in ASSET_COLS}
    for c in ("config", "purposes", "depends_on"):
        if not isinstance(row[c], str):
            row[c] = json.dumps(row[c] if row[c] is not None else ({} if c == "config" else []))
    existing = conn.execute("SELECT * FROM assets WHERE id=?", (asset["id"],)).fetchone()
    if existing:
        sets = ",".join(f"{c}=?" for c in ASSET_COLS)
        conn.execute(f"UPDATE assets SET {sets} WHERE id=?", [row[c] for c in ASSET_COLS] + [asset["id"]])
        changed = {c: [existing[c], row[c]] for c in ASSET_COLS if existing[c] != row[c]}
        log(conn, actor, "update", "asset", asset["id"], {"changed": changed}, now)
    else:
        cols = ",".join(["id"] + ASSET_COLS)
        conn.execute(f"INSERT INTO assets({cols}) VALUES({','.join('?' * (len(ASSET_COLS) + 1))})",
                     [asset["id"]] + [row[c] for c in ASSET_COLS])
        log(conn, actor, "create", "asset", asset["id"], {"name": asset.get("name")}, now)
    conn.commit()


def add_document(conn, doc: dict, passages: list[tuple[str, str]] = (), actor="system", now=None):
    conn.execute("INSERT OR REPLACE INTO documents(id,vendor,title,doc_version,source,doc_date,path,sha256,superseded_by)"
                 " VALUES(:id,:vendor,:title,:doc_version,:source,:doc_date,:path,:sha256,:superseded_by)",
                 {"path": None, "sha256": None, "superseded_by": None, **doc})
    for loc, text in passages:
        cur = conn.execute("INSERT INTO passages(document_id,location,text) VALUES(?,?,?)", (doc["id"], loc, text))
        conn.execute("INSERT INTO passages_fts(rowid,text) VALUES(?,?)", (cur.lastrowid, text))
    log(conn, actor, "create", "document", doc["id"], {"title": doc.get("title")}, now)
    conn.commit()


CLAIM_COLS = ["document_id", "location", "excerpt", "vendor", "product", "edition", "version_spec", "deployment",
              "purpose", "region", "plan", "required_config", "claim_type", "effective_date", "support_end",
              "confirmed_by", "confirmed_on"]


def upsert_claim(conn, claim: dict, actor="system", now=None):
    row = {c: claim.get(c) for c in CLAIM_COLS}
    row["claim_type"] = row["claim_type"] or "supports"
    if not isinstance(row["required_config"], str):
        row["required_config"] = json.dumps(row["required_config"] or {})
    existing = conn.execute("SELECT * FROM claims WHERE id=?", (claim["id"],)).fetchone()
    if existing:
        sets = ",".join(f"{c}=?" for c in CLAIM_COLS)
        conn.execute(f"UPDATE claims SET {sets} WHERE id=?", [row[c] for c in CLAIM_COLS] + [claim["id"]])
        changed = {c: [existing[c], row[c]] for c in CLAIM_COLS if existing[c] != row[c]}
        log(conn, actor, "update", "claim", claim["id"], {"changed": changed}, now)
    else:
        conn.execute(f"INSERT INTO claims(id,{','.join(CLAIM_COLS)}) VALUES({','.join('?' * (len(CLAIM_COLS) + 1))})",
                     [claim["id"]] + [row[c] for c in CLAIM_COLS])
        log(conn, actor, "create", "claim", claim["id"], {"document": claim.get("document_id")}, now)
    conn.commit()


def search_passages(conn, query: str, limit=5):
    """Local full-text retrieval over stored passages. The query is quoted, so imported text
    or user input can never inject FTS operators."""
    terms = [t for t in "".join(ch if ch.isalnum() else " " for ch in query).split() if t]
    if not terms:
        return []
    q = " OR ".join(f'"{t}"' for t in terms)
    return conn.execute(
        "SELECT p.id, p.document_id, p.location, p.text, d.title, d.doc_version "
        "FROM passages_fts f JOIN passages p ON p.id=f.rowid JOIN documents d ON d.id=p.document_id "
        "WHERE passages_fts MATCH ? ORDER BY rank LIMIT ?", (q, limit)).fetchall()
