"""Backup and restore: one zip holding a consistent database snapshot plus every stored evidence file, with a
manifest of hashes so a damaged or tampered backup is detected before it can replace live data."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from . import auth, db

APP_VERSION = "1.0"
DB_NAME = "quantumshield.db"
REQUIRED_TABLES = {"assets", "claims", "documents", "review_history", "audit_log", "users"}


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_backup(conn, evidence_dir: Path, out_dir: Path, now=None, prefix="qs-backup") -> Path:
    now = now or dt.datetime.now()
    out_dir.mkdir(parents=True, exist_ok=True)
    zpath = out_dir / f"{prefix}-{now.strftime('%Y%m%d-%H%M%S')}.zip"
    n = 1
    while zpath.exists():
        zpath = out_dir / f"{prefix}-{now.strftime('%Y%m%d-%H%M%S')}-{n}.zip"
        n += 1
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / DB_NAME
        dest = sqlite3.connect(str(snap))
        try:
            conn.backup(dest)  # consistent snapshot even while the app is running
        finally:
            dest.close()
        entries = {DB_NAME: _sha(snap)}
        files = sorted(p for p in evidence_dir.glob("*") if p.is_file()) if evidence_dir.exists() else []
        for p in files:
            entries[f"evidence/{p.name}"] = _sha(p)
        manifest = {"app_version": APP_VERSION, "created": now.isoformat(timespec="seconds"),
                    "evidence_files": len(files), "sha256": entries}
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, DB_NAME)
            for p in files:
                z.write(p, f"evidence/{p.name}")
            z.writestr("manifest.json", json.dumps(manifest, indent=1))
    return zpath


def _safe_member(name: str) -> bool:
    if name in (DB_NAME, "manifest.json"):
        return True
    parts = name.split("/")
    return len(parts) == 2 and parts[0] == "evidence" and parts[1] not in ("", ".", "..") and "\\" not in name \
        and ":" not in name


def verify_backup(zip_path: Path) -> dict:
    """Check structure, hashes and database integrity WITHOUT touching live data."""
    errors: list[str] = []
    manifest = None
    try:
        with zipfile.ZipFile(zip_path) as z:
            bad = [n for n in z.namelist() if not n.endswith("/") and not _safe_member(n)]
            if bad:
                return {"ok": False, "errors": [f"unexpected file in backup: {bad[0]}"], "manifest": None}
            if "manifest.json" not in z.namelist() or DB_NAME not in z.namelist():
                return {"ok": False, "errors": ["not a QuantumShield backup (manifest or database missing)"],
                        "manifest": None}
            manifest = json.loads(z.read("manifest.json"))
            with tempfile.TemporaryDirectory() as tmp:
                for name, want in manifest["sha256"].items():
                    if name not in z.namelist():
                        errors.append(f"missing from backup: {name}")
                        continue
                    if hashlib.sha256(z.read(name)).hexdigest() != want:
                        errors.append(f"damaged or altered: {name}")
                if not errors:
                    p = Path(tmp) / DB_NAME
                    p.write_bytes(z.read(DB_NAME))
                    c = sqlite3.connect(str(p))
                    try:
                        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            errors.append("database failed its integrity check")
                        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        if not REQUIRED_TABLES <= tables:
                            errors.append("database is missing required tables")
                    finally:
                        c.close()
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        return {"ok": False, "errors": [f"cannot read backup ({type(e).__name__})"], "manifest": None}
    return {"ok": not errors, "errors": errors, "manifest": manifest}


def restore_backup(conn, actor: str, zip_path: Path, db_path: Path, evidence_dir: Path, backups_dir: Path, now=None):
    """Admin only. Verifies first, takes a safety backup of the current data, then replaces it. The caller must
    reconnect afterwards (this closes `conn`). Returns the safety backup path."""
    auth.require(conn, actor, "admin")
    v = verify_backup(zip_path)
    if not v["ok"]:
        raise ValueError("backup rejected: " + "; ".join(v["errors"]))
    safety = make_backup(conn, evidence_dir, backups_dir, now, prefix="qs-before-restore")
    conn.close()
    with zipfile.ZipFile(zip_path) as z, tempfile.TemporaryDirectory() as tmp:
        z.extractall(tmp)
        for ext in ("-wal", "-shm"):
            Path(str(db_path) + ext).unlink(missing_ok=True)
        shutil.copyfile(Path(tmp) / DB_NAME, db_path)
        if evidence_dir.exists():
            shutil.rmtree(evidence_dir)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        src = Path(tmp) / "evidence"
        if src.exists():
            for p in src.iterdir():
                shutil.copyfile(p, evidence_dir / p.name)
    c2 = db.connect(str(db_path))
    db.log(c2, actor, "restore", "backup", zip_path.name, {"safety_copy": safety.name}, now)
    c2.commit()
    c2.close()
    return safety


def auto_backup(conn, evidence_dir: Path, out_dir: Path, keep: int = 14, now=None) -> Path | None:
    """Make a daily backup (at most one per 24 h) and delete the oldest beyond `keep`."""
    now = now or dt.datetime.now()
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = sorted(out_dir.glob("qs-backup-*.zip"))
    if existing and now.timestamp() - os.path.getmtime(existing[-1]) < 86400:
        return None
    path = make_backup(conn, evidence_dir, out_dir, now)
    existing = sorted(out_dir.glob("qs-backup-*.zip"))
    for old in existing[:-keep]:
        old.unlink(missing_ok=True)
    return path
