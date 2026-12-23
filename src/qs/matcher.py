"""Pure claim-matching rules. No database, no AI, no network.

A supplier *claim* describes the scope of a statement (product, version range,
deployment model, purpose, edition, region, plan, required settings).
An *asset* is what the customer actually runs.

Every scope field is compared and labelled one of:
    agree    - claim and asset both state a value and they are compatible
    differ   - both state a value and they are NOT compatible
    unknown  - the claim or the asset does not state a value (or it is unparseable)

Design rules (see docs/DECISION_TABLE.md):
  R1  A blank claim scope is "unknown", never "agree". A claim that does not say
      which deployment it covers must not be stretched over every deployment.
  R2  "differ" means the claim covers something else. It is NOT evidence that the
      asset is unsupported. Only an explicit claim_type == "excludes" that matches
      the asset on every scope field can yield "documented_unsupported".
  R3  Unparseable versions are "unknown" and go to a human.
"""
from __future__ import annotations

import datetime as dt
import re

SCOPE_FIELDS = ["version", "deployment", "edition", "region", "plan", "config"]

DEPLOYMENT_ALIASES = {
    "on premises": "on_premises", "on premise": "on_premises", "onprem": "on_premises",
    "on prem": "on_premises", "self hosted": "on_premises", "customer hosted": "on_premises",
    "hosted": "hosted", "saas": "hosted", "cloud": "hosted", "vendor hosted": "hosted",
}

# --------------------------------------------------------------------------- versions


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower().replace("_", " ").replace("-", " "))


def parse_version(text):
    """'v6.2.1' -> (6, 2, 1). Returns None if the format is not a plain dotted number."""
    t = str(text or "").strip().lower().lstrip("v")
    if not re.fullmatch(r"\d+(\.\d+)*", t):
        return None
    return tuple(int(p) for p in t.split("."))


def _cmp(a: tuple, b: tuple) -> int:
    n = max(len(a), len(b))
    a, b = a + (0,) * (n - len(a)), b + (0,) * (n - len(b))
    return (a > b) - (a < b)


def version_in_spec(installed, spec):
    """True / False / None (None = cannot decide).

    spec forms:  '6.2'      -> 6.2 and its patch releases (6.2.x)
                 '6.x'      -> any 6.*
                 '>=6.0,<7.0' -> range (comma = AND)
                 '6.2|6.4'  -> alternatives
    """
    inst = parse_version(installed)
    spec = str(spec or "").strip()
    if inst is None or not spec:
        return None
    results = []
    for alt in spec.split("|"):
        alt = alt.strip()
        r = _one_spec(inst, alt)
        if r is None:
            return None
        results.append(r)
    return any(results)


def _one_spec(inst, alt):
    if re.search(r"[<>=]", alt):
        ok = True
        for part in alt.split(","):
            m = re.fullmatch(r"\s*(>=|<=|>|<|==|=)\s*v?(\d+(?:\.\d+)*)\s*", part)
            if not m:
                return None
            op, ver = m.group(1), tuple(int(p) for p in m.group(2).split("."))
            c = _cmp(inst, ver)
            ok &= {">=": c >= 0, "<=": c <= 0, ">": c > 0, "<": c < 0, "==": c == 0, "=": c == 0}[op]
        return ok
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)(?:\.x|\.\*)?", alt.lower())
    if not m:
        return None
    pre = tuple(int(p) for p in m.group(1).split("."))
    return inst[: len(pre)] == pre


# --------------------------------------------------------------------------- fields


def _norm_deploy(v):
    n = _norm(v)
    return DEPLOYMENT_ALIASES.get(n, n.replace(" ", "_"))


def compare_field(name: str, claim_val, asset_val, asset_config=None):
    """Return (state, note)."""
    if name == "config":
        return _compare_config(claim_val, asset_config or {})
    c_blank = not str(claim_val or "").strip()
    a_blank = not str(asset_val or "").strip()
    if c_blank:
        return "unknown", f"claim does not state {name}"
    if _norm(claim_val) in ("any", "all"):
        return "agree", f"claim covers any {name}"
    if a_blank:
        return "unknown", f"asset record has no {name}"
    if name == "version":
        r = version_in_spec(asset_val, claim_val)
        if r is None:
            return "unknown", f"cannot compare version '{asset_val}' with '{claim_val}'"
        return ("agree" if r else "differ"), f"installed {asset_val} vs claimed {claim_val}"
    norm = _norm_deploy if name == "deployment" else _norm
    options = [norm(x) for x in str(claim_val).split("|")]
    ok = norm(asset_val) in options
    return ("agree" if ok else "differ"), f"installed {asset_val} vs claimed {claim_val}"


def _compare_config(required, actual):
    if not required:
        return "agree", "claim requires no specific settings"
    states = []
    for k, v in required.items():
        if k not in actual:
            states.append("unknown")
        elif _norm(actual[k]) == _norm(v):
            states.append("agree")
        else:
            states.append("differ")
    if "differ" in states:
        return "differ", f"required settings {required} vs configured {actual}"
    if "unknown" in states:
        return "unknown", f"required settings {required} not all recorded on the asset"
    return "agree", f"required settings {required} present"


# --------------------------------------------------------------------------- claims


def canon(aliases: dict | None, kind: str, value) -> str:
    """Normalised name after applying the organisation's alias table (e.g. 'Paynet Payment Gateway' = 'Paynet Gateway')."""
    n = _norm(value)
    return (aliases or {}).get((kind, n), n)


def same_product(asset: dict, claim: dict, aliases: dict | None = None) -> bool:
    return (canon(aliases, "vendor", claim["vendor"]) == canon(aliases, "vendor", asset["vendor"])
            and canon(aliases, "product", claim["product"]) == canon(aliases, "product", asset["product"]))


def match_claim(asset: dict, claim: dict, purpose: str, as_of: dt.date, max_age_days: int = 540,
                superseded: bool = False, aliases: dict | None = None) -> dict:
    """Compare one claim with one asset for one purpose."""
    out = {"claim_id": claim["id"], "claim_type": claim["claim_type"], "fields": {}, "expired": False,
           "expired_reason": "", "location": claim.get("location", "")}
    if not same_product(asset, claim, aliases):
        out["relevance"] = "other_product"
        out["scope"] = "none"
        return out
    if _norm(claim["purpose"]) != _norm(purpose):
        out["relevance"] = "other_purpose"
        out["scope"] = "none"
        return out
    out["relevance"] = "relevant"
    cfg = asset.get("config") or {}
    for f in SCOPE_FIELDS:
        cv = claim.get({"version": "version_spec", "config": "required_config"}.get(f, f))
        av = asset.get(f) if f != "config" else None
        state, note = compare_field(f, cv, av, cfg)
        out["fields"][f] = {"claim": cv if f != "config" else (cv or {}), "asset": av if f != "config" else cfg,
                            "state": state, "note": note}
    states = [v["state"] for v in out["fields"].values()]
    out["scope"] = "mismatch" if "differ" in states else ("full" if all(s == "agree" for s in states) else "partial")
    # freshness (R: stale evidence is never used silently)
    eff = _date(claim.get("effective_date"))
    end = _date(claim.get("support_end"))
    if superseded:
        out["expired"], out["expired_reason"] = True, "source document was superseded"
    elif end and end < as_of:
        out["expired"], out["expired_reason"] = True, f"support period ended {end}"
    elif eff and (as_of - eff).days > max_age_days:
        out["expired"], out["expired_reason"] = True, f"evidence dated {eff} is older than {max_age_days} days"
    elif eff is None:
        out["expired"], out["expired_reason"] = True, "evidence has no date"
    return out


def _date(v):
    if not v:
        return None
    if isinstance(v, dt.date):
        return v
    return dt.date.fromisoformat(str(v)[:10])


# --------------------------------------------------------------------------- aggregation

STATUS_TEXT = {
    "documented_supported": "Supplier documentation covers this installation",
    "documented_unsupported": "Supplier explicitly excludes this installation",
    "partial": "Supplier statement may apply; some scope fields are unknown",
    "stale": "Only expired or superseded evidence matches",
    "conflicting": "Documents contradict each other",
    "unverified": "Evidence is insufficient",
}


def documentation_status(matches: list[dict]) -> dict:
    """Aggregate per-claim matches for ONE asset+purpose into a documentation status."""
    rel = [m for m in matches if m["relevance"] == "relevant"]
    fresh = [m for m in rel if not m["expired"]]
    sup_full = [m for m in fresh if m["claim_type"] == "supports" and m["scope"] == "full"]
    exc_full = [m for m in fresh if m["claim_type"] == "excludes" and m["scope"] == "full"]
    stale_full = [m for m in rel if m["expired"] and m["scope"] == "full"]
    partial = [m for m in fresh if m["claim_type"] == "supports" and m["scope"] == "partial"]
    other_purpose = [m for m in matches if m["relevance"] == "other_purpose"]

    reasons: list[str] = []
    if sup_full and exc_full:
        status, ids = "conflicting", [m["claim_id"] for m in sup_full + exc_full]
        reasons.append("a supporting and an excluding claim both match every scope field")
    elif exc_full:
        status, ids = "documented_unsupported", [m["claim_id"] for m in exc_full]
        reasons.append("explicit exclusion matches every scope field")
    elif sup_full:
        status, ids = "documented_supported", [m["claim_id"] for m in sup_full]
        reasons.append("every scope field agrees; evidence is current")
    elif stale_full:
        status, ids = "stale", [m["claim_id"] for m in stale_full]
        reasons += [f"{m['claim_id']}: {m['expired_reason']}" for m in stale_full]
    elif partial:
        status, ids = "partial", [m["claim_id"] for m in partial]
        reasons.append("no field differs, but some fields are unknown")
    else:
        status, ids = "unverified", []
        if not rel and not other_purpose:
            reasons.append("no supplier claim found for this vendor and product")
        elif not rel and other_purpose:
            reasons.append("claims exist only for a different cryptographic purpose")
        else:
            reasons.append("claims exist but cover a different scope (see differing fields)")
    gap = _gap_type(status, rel, other_purpose)
    best = _best(rel)
    return {"status": status, "text": STATUS_TEXT[status], "reasons": reasons, "evidence_ids": ids,
            "best": best, "gap": gap}


def _gap_type(status, rel, other_purpose):
    if status == "documented_supported":
        return "none"
    if status == "stale":
        return "stale_evidence"
    if status == "conflicting":
        return "conflict"
    if status == "documented_unsupported":
        return "excluded"
    if status == "partial":
        return "unknown_fields"
    if not rel and not other_purpose:
        return "no_evidence"
    if not rel:
        return "wrong_purpose_only"
    return "scope_mismatch"


def _best(rel):
    if not rel:
        return None
    order = {"full": 3, "partial": 2, "mismatch": 1}
    return max(rel, key=lambda m: (order[m["scope"]], not m["expired"],
                                   sum(v["state"] == "agree" for v in m["fields"].values())))
