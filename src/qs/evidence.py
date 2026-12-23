"""PDF / text evidence capture.

Safety stance: an uploaded file is untrusted data. We check its type and size, hash it, extract plain text per page
with pypdf (which does not run scripts), store the text, and never interpret it as instructions. A supplier claim can
only be created by a designated reviewer, and its excerpt must literally appear on the cited page.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
from pathlib import Path

from . import auth, db, reviews, vocab

MAX_BYTES = 20_000_000
MAX_PAGES = 300
MIN_EXCERPT, MAX_EXCERPT = 15, 600
PURPOSES = {"key_establishment", "digital_signature", "certificate"}


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _extract_pdf(raw: bytes) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise RuntimeError("pypdf is not installed. Run: python -m pip install pypdf") from e
    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise ValueError("encrypted PDFs are not supported; supply an unprotected copy")
        if len(reader.pages) > MAX_PAGES:
            raise ValueError(f"PDF has more than {MAX_PAGES} pages")
        return [(p.extract_text() or "") for p in reader.pages]
    except ValueError:
        raise
    except Exception as e:  # malformed file: report, never crash the app
        raise ValueError(f"could not read PDF: {type(e).__name__}") from e


def _extract_txt(raw: bytes) -> list[str]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("text file must be UTF-8")
    if "\x00" in text:
        raise ValueError("file looks binary, not text")
    chunks = [c.strip() for c in re.split(r"\n\s*\n", text) if c.strip()]
    return chunks or [""]


def ingest(conn, raw: bytes, filename: str, meta: dict, evidence_dir: Path, actor="system",
           supersedes: str | None = None, now=None) -> dict:
    """Store a document and its per-page text. meta needs: id, vendor, title, doc_version, source, doc_date."""
    if actor != "system":
        auth.require(conn, actor, "upload_evidence")
    for k in ("id", "vendor", "title", "doc_version", "doc_date"):
        if not str(meta.get(k) or "").strip():
            raise ValueError(f"missing document field: {k}")
    dt.date.fromisoformat(meta["doc_date"])
    if len(raw) > MAX_BYTES:
        raise ValueError(f"file larger than {MAX_BYTES // 1_000_000} MB")
    is_pdf = raw[:5] == b"%PDF-"
    is_txt_name = filename.lower().endswith(".txt")
    if not is_pdf and not is_txt_name:
        raise ValueError("only PDF (checked by content) and .txt files are accepted")
    sha = hashlib.sha256(raw).hexdigest()
    dup = conn.execute("SELECT id FROM documents WHERE sha256=?", (sha,)).fetchone()
    if dup:
        return {"status": "duplicate", "document_id": dup["id"], "sha256": sha}
    if conn.execute("SELECT 1 FROM documents WHERE id=?", (meta["id"],)).fetchone():
        raise ValueError(f"document id '{meta['id']}' already exists with different content; "
                         "use a new id or version and pass supersedes=")
    pages = _extract_pdf(raw) if is_pdf else _extract_txt(raw)
    label = "page" if is_pdf else "paragraph"
    # Name comes from the hash, never from user input. 16 hex chars keeps Windows paths short (260-char limit);
    # the full hash is stored in the database and used for duplicate detection.
    path = evidence_dir / f"{sha[:16]}{'.pdf' if is_pdf else '.txt'}"
    try:
        evidence_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    except OSError as e:
        raise ValueError(f"could not save the file ({type(e).__name__}). If your project folder path is very long "
                         f"(Windows limit is about 260 characters), move the project to a shorter path such as "
                         f"C:\\dev\\quantumshield. Nothing was recorded.") from e
    passages = [(f"{label} {i}", t) for i, t in enumerate(pages, 1) if t.strip()]
    empty = [i for i, t in enumerate(pages, 1) if not t.strip()]
    db.add_document(conn, {"source": "uploaded evidence", **meta, "path": str(path), "sha256": sha},
                    passages, actor, now)
    if supersedes:
        if not conn.execute("SELECT 1 FROM documents WHERE id=?", (supersedes,)).fetchone():
            raise ValueError(f"unknown document to supersede: {supersedes}")
        conn.execute("UPDATE documents SET superseded_by=? WHERE id=?", (meta["id"], supersedes))
        db.log(conn, actor, "supersede", "document", supersedes, {"by": meta["id"]}, now)
        conn.commit()
    return {"status": "added", "document_id": meta["id"], "sha256": sha, "units": len(pages), "unit": label,
            "units_without_text": empty, "superseded": supersedes}


def passage_text(conn, document_id: str, location: str) -> str | None:
    row = conn.execute("SELECT text FROM passages WHERE document_id=? AND location=?",
                       (document_id, location)).fetchone()
    return row["text"] if row else None


def capture_claim(conn, document_id: str, location: str, excerpt: str, fields: dict, reviewer: str,
                  now=None) -> str:
    """Reviewer turns a quoted passage into a structured claim. Returns the new claim id."""
    if reviews._role(conn, reviewer) not in reviews.REVIEW_ROLES:
        raise PermissionError(f"'{reviewer}' is not a designated reviewer")
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
    if not doc:
        raise ValueError("unknown document")
    text = passage_text(conn, document_id, location)
    if text is None:
        raise ValueError(f"no stored text for {location}")
    ex = excerpt.strip()
    if not (MIN_EXCERPT <= len(ex) <= MAX_EXCERPT):
        raise ValueError(f"excerpt must be {MIN_EXCERPT}-{MAX_EXCERPT} characters")
    if _squash(ex) not in _squash(text):
        raise ValueError(f"excerpt does not appear on {location} of {document_id}")
    purpose = fields.get("purpose")
    if purpose not in PURPOSES:
        raise ValueError(f"purpose must be one of {sorted(PURPOSES)}")
    fields = dict(fields)
    fields["deployment"] = vocab.normalize_deployment(fields.get("deployment", ""))
    fields["version_spec"] = vocab.validate_version_spec(fields.get("version_spec", ""))
    for k, label in (("vendor", "Vendor"), ("product", "Product"), ("edition", "Edition"), ("plan", "Plan"),
                     ("region", "Region")):
        fields[k] = vocab.clean_text_field(fields.get(k, ""), label)
    if fields.get("claim_type", "supports") not in ("supports", "excludes"):
        raise ValueError("claim_type must be supports or excludes")
    for k in ("vendor", "product"):
        if not str(fields.get(k) or "").strip():
            raise ValueError(f"claim needs {k}")
    n = conn.execute("SELECT COUNT(*) c FROM claims WHERE document_id=?", (document_id,)).fetchone()["c"] + 1
    cid = f"C-{document_id}-{location.replace(' ', '')}-{n}"
    today = (now or dt.datetime.now()).date().isoformat()
    db.upsert_claim(conn, {**fields, "id": cid, "document_id": document_id, "location": location, "excerpt": ex,
                           "effective_date": fields.get("effective_date") or doc["doc_date"],
                           "confirmed_by": reviewer, "confirmed_on": today}, reviewer, now)
    return cid


def withdraw_claim(conn, reviewer: str, claim_id: str, reason: str, now=None) -> None:
    """Correct a mistake: the claim stops counting, is kept for the record, and any decision that relied on it is
    reopened (its evidence fingerprint changes). Reviewers only."""
    auth.require(conn, reviewer, "decide")
    if not str(reason or "").strip():
        raise ValueError("say why the claim is being withdrawn")
    row = conn.execute("SELECT withdrawn_by FROM claims WHERE id=?", (claim_id,)).fetchone()
    if not row:
        raise ValueError("unknown claim")
    if row["withdrawn_by"]:
        raise ValueError("already withdrawn")
    conn.execute("UPDATE claims SET withdrawn_by=?, withdrawn_reason=? WHERE id=?", (reviewer, reason.strip(), claim_id))
    db.log(conn, reviewer, "claim_withdrawn", "claim", claim_id, {"reason": reason.strip()}, now)
    conn.commit()
