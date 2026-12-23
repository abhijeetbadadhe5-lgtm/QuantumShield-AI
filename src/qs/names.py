"""Link different spellings of the same vendor or product, so evidence is not missed because of a naming difference."""
from . import auth, db, vocab


def add_alias(conn, actor: str, kind: str, alias: str, canonical: str, now=None) -> None:
    auth.require(conn, actor, "manage_names")
    if kind not in ("vendor", "product"):
        raise ValueError("kind must be vendor or product")
    alias, canonical = vocab.clean_text_field(alias, "Name", 120), vocab.clean_text_field(canonical, "Name", 120)
    if not alias or not canonical or alias.lower() == canonical.lower():
        raise ValueError("enter two different names")
    conn.execute("INSERT INTO aliases(kind,alias,canonical,created_by) VALUES(?,?,?,?) "
                 "ON CONFLICT(kind,alias) DO UPDATE SET canonical=excluded.canonical", (kind, alias, canonical, actor))
    db.log(conn, actor, "alias_added", "alias", f"{kind}:{alias}", {"canonical": canonical}, now)
    conn.commit()


def remove_alias(conn, actor: str, kind: str, alias: str, now=None) -> None:
    auth.require(conn, actor, "manage_names")
    conn.execute("DELETE FROM aliases WHERE kind=? AND alias=?", (kind, alias))
    db.log(conn, actor, "alias_removed", "alias", f"{kind}:{alias}", {}, now)
    conn.commit()


def list_aliases(conn):
    return [dict(r) for r in conn.execute("SELECT kind,alias,canonical,created_by FROM aliases ORDER BY kind,alias")]
