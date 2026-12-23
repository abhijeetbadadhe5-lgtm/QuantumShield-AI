"""Accounts, passwords, lockout and permissions. Standard library only (scrypt), no external service.

What this is: individual accounts with salted scrypt hashes, a password policy, temporary lockout after repeated
failures, forced change of admin-issued passwords, and role-based permissions. Every event is audit-logged.
What this is not: single sign-on, multi-factor authentication, or protection for a server exposed to the internet.
For a shared server, put it behind your organisation's TLS reverse proxy / VPN (see docs/DEPLOYMENT.md).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re

from . import db

MAX_FAILURES = 5
LOCK_MINUTES = 15
MIN_PASSWORD = 12
ROLES = ("viewer", "owner", "analyst", "reviewer", "admin")

ROLE_HELP = {
    "viewer": "Can look at everything, change nothing.",
    "owner": "Records and edits the systems they are responsible for.",
    "analyst": "Everything an owner can, plus upload supplier documents and manage supplier questions.",
    "reviewer": "Everything an analyst can, plus confirm claims, accept tests and record approvals.",
    "admin": "Everything, plus people, settings, backups and the activity log.",
}

# permission -> roles allowed
PERMS = {
    "edit_systems": {"owner", "analyst", "reviewer", "admin"},
    "upload_evidence": {"analyst", "reviewer", "admin"},
    "manage_questions": {"analyst", "reviewer", "admin"},
    "decide": {"reviewer", "admin"},
    "manage_names": {"reviewer", "admin"},
    "admin": {"admin"},
}

COMMON = {"password1234", "password123!", "passwordpassword", "123456789012", "qwertyuiop12", "letmein12345",
          "administrator", "quantumshield", "welcome12345", "changeme1234"}


class AuthError(Exception):
    """Message is safe to show to the user."""


def can(role: str | None, permission: str) -> bool:
    return role in PERMS.get(permission, set())


# ---------------------------------------------------------------------------------------------- hashing

def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt, want = stored.split("$")
        got = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(want) // 2)
        return hmac.compare_digest(got.hex(), want)
    except (ValueError, TypeError):
        return False


def check_policy(name: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters. A short sentence you will remember works well.")
    low = password.lower()
    if low in COMMON or len(set(password)) < 5:
        raise AuthError("That password is too easy to guess. Try a few unrelated words.")
    first = re.split(r"\W+", name.strip().lower())[0] if name.strip() else ""
    if first and len(first) >= 4 and first in low:
        raise AuthError("The password should not contain your name.")


def _clean_name(name: str) -> str:
    n = re.sub(r"\s+", " ", (name or "").strip())
    if not 2 <= len(n) <= 60:
        raise AuthError("Enter a name of 2 to 60 characters.")
    if re.search(r"[\x00-\x1f<>]", n):
        raise AuthError("The name contains characters that are not allowed.")
    return n


def _now(now):
    return now or dt.datetime.now()


# ---------------------------------------------------------------------------------------------- accounts

def first_run_needed(conn) -> bool:
    """True until at least one active account with a password exists."""
    return conn.execute("SELECT 1 FROM users WHERE active=1 AND pw_hash IS NOT NULL LIMIT 1").fetchone() is None


def create_first_admin(conn, name: str, password: str, now=None) -> dict:
    if not first_run_needed(conn):
        raise AuthError("Setup is already complete.")
    name = _clean_name(name)
    check_policy(name, password)
    conn.execute("INSERT INTO users(name,role,pw_hash,active,created_at) VALUES(?,?,?,1,?) "
                 "ON CONFLICT(name) DO UPDATE SET role='admin', pw_hash=excluded.pw_hash, active=1",
                 (name, "admin", hash_password(password), _now(now).isoformat(timespec="seconds")))
    db.log(conn, name, "first_admin_created", "user", name, {}, now)
    conn.commit()
    return get_user(conn, name)


def get_user(conn, name: str) -> dict | None:
    r = conn.execute("SELECT name,role,active,must_change,pw_hash IS NOT NULL AS has_login FROM users WHERE name=?",
                     (name,)).fetchone()
    return dict(r) if r else None


def require(conn, actor: str, permission: str) -> dict:
    u = get_user(conn, actor)
    if not u or not u["active"] or not can(u["role"], permission):
        raise PermissionError(f"'{actor}' is not allowed to do this")
    return u


def authenticate(conn, name: str, password: str, now=None) -> dict:
    """Return the user, or raise AuthError with a deliberately vague message (it never reveals whether the name
    exists). Locks the account for LOCK_MINUTES after MAX_FAILURES wrong passwords."""
    now = _now(now)
    name = (name or "").strip()
    row = conn.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
    generic = AuthError("Incorrect name or password.")
    if row is None or not row["active"] or not row["pw_hash"]:
        db.log(conn, name[:60], "login_failed", "user", name[:60], {"reason": "unknown or no login"}, now)
        conn.commit()
        verify_password(password or "", hash_password("x"))  # keep timing similar for unknown names
        raise generic
    if row["locked_until"] and dt.datetime.fromisoformat(row["locked_until"]) > now:
        mins = int((dt.datetime.fromisoformat(row["locked_until"]) - now).total_seconds() // 60) + 1
        db.log(conn, name, "login_blocked", "user", name, {"reason": "locked"}, now)
        conn.commit()
        raise AuthError(f"Too many attempts. This account is locked for about {mins} more minute(s).")
    if not verify_password(password or "", row["pw_hash"]):
        fails = row["failed_attempts"] + 1
        lock = None
        if fails >= MAX_FAILURES:
            lock = (now + dt.timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds")
            fails = 0
        conn.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE name=?", (fails, lock, name))
        db.log(conn, name, "login_failed", "user", name, {"locked": bool(lock)}, now)
        conn.commit()
        raise generic
    conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE name=?", (name,))
    db.log(conn, name, "login_ok", "user", name, {}, now)
    conn.commit()
    return get_user(conn, name)


def change_password(conn, name: str, old: str, new: str, now=None) -> None:
    row = conn.execute("SELECT pw_hash FROM users WHERE name=? AND active=1", (name,)).fetchone()
    if not row or not verify_password(old, row["pw_hash"]):
        raise AuthError("The current password is not correct.")
    if verify_password(new, row["pw_hash"]):
        raise AuthError("Choose a password you have not used just now.")
    check_policy(name, new)
    conn.execute("UPDATE users SET pw_hash=?, must_change=0 WHERE name=?", (hash_password(new), name))
    db.log(conn, name, "password_changed", "user", name, {}, now)
    conn.commit()


# ---------------------------------------------------------------------------------------------- admin

def _admins(conn):
    return conn.execute("SELECT COUNT(*) c FROM users WHERE role='admin' AND active=1 AND pw_hash IS NOT NULL"
                        ).fetchone()["c"]


def create_user(conn, actor: str, name: str, role: str, temp_password: str, now=None) -> None:
    require(conn, actor, "admin")
    name = _clean_name(name)
    if role not in ROLES:
        raise AuthError("Unknown role.")
    check_policy(name, temp_password)
    if conn.execute("SELECT 1 FROM users WHERE name=? AND pw_hash IS NOT NULL", (name,)).fetchone():
        raise AuthError("A person with that name already exists.")
    conn.execute("INSERT INTO users(name,role,pw_hash,active,must_change,created_at) VALUES(?,?,?,1,1,?) "
                 "ON CONFLICT(name) DO UPDATE SET role=excluded.role, pw_hash=excluded.pw_hash, active=1, "
                 "must_change=1, failed_attempts=0, locked_until=NULL",
                 (name, role, hash_password(temp_password), _now(now).isoformat(timespec="seconds")))
    db.log(conn, actor, "user_created", "user", name, {"role": role}, now)
    conn.commit()


def set_role(conn, actor: str, name: str, role: str, now=None) -> None:
    require(conn, actor, "admin")
    if role not in ROLES:
        raise AuthError("Unknown role.")
    u = get_user(conn, name)
    if not u:
        raise AuthError("No such person.")
    if u["role"] == "admin" and role != "admin" and _admins(conn) <= 1:
        raise AuthError("There must always be at least one active administrator.")
    conn.execute("UPDATE users SET role=? WHERE name=?", (role, name))
    db.log(conn, actor, "role_changed", "user", name, {"role": role}, now)
    conn.commit()


def set_active(conn, actor: str, name: str, active: bool, now=None) -> None:
    require(conn, actor, "admin")
    u = get_user(conn, name)
    if not u:
        raise AuthError("No such person.")
    if not active and u["role"] == "admin" and u["has_login"] and _admins(conn) <= 1:
        raise AuthError("There must always be at least one active administrator.")
    conn.execute("UPDATE users SET active=? WHERE name=?", (1 if active else 0, name))
    db.log(conn, actor, "user_activated" if active else "user_deactivated", "user", name, {}, now)
    conn.commit()


def reset_password(conn, actor: str, name: str, temp_password: str, now=None) -> None:
    require(conn, actor, "admin")
    if not get_user(conn, name):
        raise AuthError("No such person.")
    check_policy(name, temp_password)
    conn.execute("UPDATE users SET pw_hash=?, must_change=1, failed_attempts=0, locked_until=NULL WHERE name=?",
                 (hash_password(temp_password), name))
    db.log(conn, actor, "password_reset", "user", name, {}, now)
    conn.commit()


def list_users(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT name, role, active, must_change, pw_hash IS NOT NULL AS has_login, created_at FROM users "
        "ORDER BY active DESC, role, name")]
