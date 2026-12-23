"""Combine matcher rules with stored records.

Four layers are kept SEPARATE for every (asset, purpose) pair - they are never merged into one score:
    1. documentation  - what the supplier's dated, reviewer-confirmed documents say
    2. testing        - an accepted lab test that covers the installed version and settings
    3. deployment     - an accepted production check covering the installed version and settings
    4. decision       - the latest human decision, valid only while its evidence fingerprint is unchanged
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json

from . import db, matcher

DEFAULT_MAX_AGE_DAYS = 540


def today() -> dt.date:
    return dt.date.today()


def get_asset(conn, asset_id):
    row = conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
    return db.asset_dict(row) if row else None


def all_assets(conn):
    return [db.asset_dict(r) for r in conn.execute("SELECT * FROM assets ORDER BY id")]


def _claims_with_doc(conn):
    rows = conn.execute(
        "SELECT c.*, d.title AS doc_title, d.doc_version, d.superseded_by, d.doc_date AS document_date "
        "FROM claims c LEFT JOIN documents d ON d.id=c.document_id WHERE c.withdrawn_by IS NULL").fetchall()
    return [db.claim_dict(r) for r in rows]


# --------------------------------------------------------------------------- tests / deployment


def _test_layer(conn, asset, purpose, kind):
    rows = conn.execute("SELECT * FROM tests WHERE asset_id=? AND purpose=? AND kind=? ORDER BY test_date DESC",
                        (asset["id"], purpose, kind)).fetchall()
    if not rows:
        return {"status": "none", "text": "no record", "test_id": None}
    covering = []
    for r in rows:
        same_v = matcher.parse_version(r["tested_version"]) == matcher.parse_version(asset.get("version")) \
            and matcher.parse_version(asset.get("version")) is not None
        tested_cfg = db.jload(r["tested_config"], {})
        same_cfg = all(str(asset["config"].get(k)) == str(v) for k, v in tested_cfg.items())
        if same_v and same_cfg:
            covering.append(r)
    if not covering:
        r = rows[0]
        return {"status": "not_covering", "test_id": r["id"],
                "text": f"latest record covers version {r['tested_version']}, not installed {asset.get('version')}"}
    r = covering[0]
    if r["result"] == "fail":
        return {"status": "failed", "test_id": r["id"], "text": "covering test failed"}
    if r["result"] == "pending":
        return {"status": "pending", "test_id": r["id"], "text": "covering test planned"}
    if not r["accepted_by"]:
        return {"status": "pass_unaccepted", "test_id": r["id"], "text": "passed but not accepted by a reviewer"}
    return {"status": "accepted_pass", "test_id": r["id"], "text": f"accepted by {r['accepted_by']}"}


# --------------------------------------------------------------------------- fingerprint


def fingerprint(asset: dict, purpose: str, claims_for_pair: list[dict]) -> str:
    """Hash of everything a decision depended on: the installed product's identity and the
    supplier claims about that vendor/product/purpose. Tests are NOT included (accepting a test
    after sign-off should not silently reopen the decision). Claims about other products or
    other purposes are not included either, so unrelated vendor updates reopen nothing."""
    payload = {
        "asset": {k: asset.get(k) for k in ("vendor", "product", "edition", "version", "deployment", "region",
                                            "plan", "config")},
        "purpose": purpose,
        "claims": sorted(
            [{k: c.get(k) for k in ("id", "version_spec", "deployment", "edition", "region", "plan",
                                    "required_config", "claim_type", "effective_date", "support_end", "excerpt",
                                    "doc_version", "superseded_by")} for c in claims_for_pair],
            key=lambda x: x["id"]),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def load_aliases(conn) -> dict:
    return {(r["kind"], matcher._norm(r["alias"])): matcher._norm(r["canonical"])
            for r in conn.execute("SELECT kind,alias,canonical FROM aliases")}


def _pair_claims(asset, purpose, claims, aliases=None):
    return [c for c in claims if matcher.same_product(asset, c, aliases)
            and matcher._norm(c["purpose"]) == matcher._norm(purpose)]


def _similar(a: str, b: str) -> bool:
    a, b = matcher._norm(a), matcher._norm(b)
    return a != b and (a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.75)


def name_hints(asset, claims, aliases=None) -> list[dict]:
    """Names in supplier documents that look like this asset's vendor or product but do not match exactly. A
    renamed product is the commonest reason for a false 'no evidence'; show it so a person can link the names."""
    hints, seen = [], set()
    for c in claims:
        for kind in ("vendor", "product"):
            cv, av = c[kind], asset[kind]
            if matcher.canon(aliases, kind, cv) != matcher.canon(aliases, kind, av) and _similar(cv, av):
                other_ok = (kind == "vendor") or matcher.canon(aliases, "vendor", c["vendor"]) == matcher.canon(
                    aliases, "vendor", asset["vendor"])
                if other_ok and (kind, cv) not in seen:
                    seen.add((kind, cv))
                    hints.append({"kind": kind, "in_documents": cv, "in_inventory": av})
    return hints


# --------------------------------------------------------------------------- decision state


def _decision_layer(conn, asset, purpose, fp, as_of):
    row = conn.execute("SELECT * FROM review_history WHERE asset_id=? AND purpose=? ORDER BY seq DESC LIMIT 1",
                       (asset["id"], purpose)).fetchone()
    if not row:
        return {"state": "none", "text": "no decision recorded", "last": None}
    last = dict(row)
    if row["fingerprint"] != fp:
        return {"state": "reopened", "last": last,
                "text": f"previous '{row['decision']}' by {row['reviewer']} no longer applies: "
                        "the asset or the relevant evidence changed"}
    if row["decision"] == "exception" and row["expires"] and dt.date.fromisoformat(row["expires"]) < as_of:
        return {"state": "exception_expired", "last": last, "text": f"exception expired {row['expires']}"}
    return {"state": row["decision"], "last": last, "text": f"{row['decision']} by {row['reviewer']}"}


# --------------------------------------------------------------------------- public API


def evaluate(conn, asset_id: str, purpose: str, as_of: dt.date | None = None,
             max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> dict:
    as_of = as_of or today()
    asset = get_asset(conn, asset_id)
    claims = _claims_with_doc(conn)
    aliases = load_aliases(conn)
    matches = []
    for c in claims:
        m = matcher.match_claim(asset, c, purpose, as_of, max_age_days, superseded=bool(c.get("superseded_by")),
                                aliases=aliases)
        m["doc_title"], m["doc_version"], m["excerpt"] = c.get("doc_title"), c.get("doc_version"), c.get("excerpt")
        m["document_id"] = c.get("document_id")
        matches.append(m)
    doc = matcher.documentation_status(matches)
    pair = _pair_claims(asset, purpose, claims, aliases)
    fp = fingerprint(asset, purpose, pair)
    return {
        "asset": asset, "purpose": purpose, "as_of": as_of.isoformat(), "documentation": doc, "matches": matches,
        "testing": _test_layer(conn, asset, purpose, "lab"),
        "deployment": _test_layer(conn, asset, purpose, "production"),
        "decision": _decision_layer(conn, asset, purpose, fp, as_of),
        "fingerprint": fp,
        "name_hints": name_hints(asset, claims, aliases) if doc["status"] == "unverified" else [],
    }


def evaluate_all(conn, as_of=None, max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> list[dict]:
    out = []
    for a in all_assets(conn):
        for p in a["purposes"]:
            out.append(evaluate(conn, a["id"], p, as_of, max_age_days))
    return out


def affected_by_document(conn, document_id: str) -> list[tuple[str, str]]:
    """Which (asset, purpose) reviews depend on claims from this document? Use this to preview what
    a vendor roadmap or release-note change would reopen."""
    claims = _claims_with_doc(conn)
    aliases = load_aliases(conn)
    doc_claims = [c for c in claims if c["document_id"] == document_id]
    pairs = set()
    for a in all_assets(conn):
        for p in a["purposes"]:
            if any(c in _pair_claims(a, p, claims, aliases) for c in doc_claims):
                pairs.add((a["id"], p))
    return sorted(pairs)


def summary(conn, as_of=None, max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> dict:
    """Coverage with explicit numerators and denominators. Deliberately NOT a single score."""
    ev = evaluate_all(conn, as_of, max_age_days)
    n = len(ev)

    def cnt(f):
        return sum(1 for e in ev if f(e))

    return {
        "denominator_asset_purpose_pairs": n,
        "documentation_supported": cnt(lambda e: e["documentation"]["status"] == "documented_supported"),
        "documentation_unsupported_explicit": cnt(lambda e: e["documentation"]["status"] == "documented_unsupported"),
        "accepted_lab_test_covering_installed": cnt(lambda e: e["testing"]["status"] == "accepted_pass"),
        "production_verified": cnt(lambda e: e["deployment"]["status"] == "accepted_pass"),
        "human_approved_current": cnt(lambda e: e["decision"]["state"] == "approved"),
        "missing_evidence": cnt(lambda e: e["documentation"]["gap"] in ("no_evidence", "wrong_purpose_only",
                                                                         "scope_mismatch", "unknown_fields")),
        "conflicting_evidence": cnt(lambda e: e["documentation"]["status"] == "conflicting"),
        "expired_evidence": cnt(lambda e: e["documentation"]["status"] == "stale"),
        "reopened_reviews": cnt(lambda e: e["decision"]["state"] == "reopened"),
        "assets": len(all_assets(conn)),
    }
