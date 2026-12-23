"""Controlled vocabulary and input checks, so a typo cannot silently turn into a wrong result."""
from __future__ import annotations

import re

from . import matcher

PURPOSES = {
    "key_establishment": "Key agreement / key exchange (e.g. hybrid ML-KEM in TLS)",
    "digital_signature": "Digital signatures (e.g. ML-DSA, SLH-DSA)",
    "certificate": "Certificates / PKI",
}
DEPLOYMENTS = {
    "on_premises": "On premises / self-hosted",
    "hosted": "Hosted by the supplier (SaaS / cloud)",
    "any": "Any deployment (the document says so)",
}


def normalize_deployment(value: str) -> str:
    """'' stays '' (not stated). Raises ValueError for anything that is not a recognised deployment."""
    v = (value or "").strip()
    if not v:
        return ""
    if v.lower() in ("any", "all"):
        return "any"
    n = matcher._norm_deploy(v)
    if n in ("on_premises", "hosted"):
        return n
    raise ValueError(f"Deployment '{value}' is not recognised. Choose on premises, hosted, or any.")


def validate_version_spec(spec: str) -> str:
    """Return the cleaned spec; raise ValueError with a helpful message if the rule cannot be evaluated."""
    s = (spec or "").strip()
    if not s or s.lower() in ("any", "all"):
        return "any" if s else ""
    for alt in s.split("|"):
        if matcher._one_spec((1, 0), alt.strip()) is None:
            raise ValueError(f"'{alt.strip()}' is not a version rule I can evaluate. Examples: 6.2   6.x   "
                             ">=6.0,<7.0   6.2|6.4")
    return s


def describe_spec(spec: str) -> str:
    """Plain-language reading of a version rule, shown live so the reviewer can check their own input."""
    s = (spec or "").strip()
    if not s:
        return "Not stated: the document gives no version, so this stays 'unknown' for matching."
    if s.lower() in ("any", "all"):
        return "Any version."
    parts = []
    for alt in s.split("|"):
        a = alt.strip()
        if re.search(r"[<>=]", a):
            bits = []
            for p in a.split(","):
                m = re.fullmatch(r"\s*(>=|<=|>|<|==|=)\s*v?([\d.]+)\s*", p)
                if not m:
                    return "I cannot read that rule."
                bits.append({">=": "at least", "<=": "at most", ">": "above", "<": "below", "==": "exactly",
                             "=": "exactly"}[m.group(1)] + " " + m.group(2))
            parts.append("versions " + " and ".join(bits))
        elif re.fullmatch(r"v?\d+(?:\.\d+)*\.(?:x|\*)", a.lower()):
            parts.append(f"any {a.lower().lstrip('v')[:-2]}.x release")
        elif re.fullmatch(r"v?\d+(?:\.\d+)*", a.lower()):
            parts.append(f"{a.lstrip('vV')} and its patch releases ({a.lstrip('vV')}.x)")
        else:
            return "I cannot read that rule."
    return "; or ".join(parts)


def clean_text_field(value: str, label: str, max_len: int = 80) -> str:
    v = re.sub(r"\s+", " ", (value or "").strip())
    if len(v) > max_len:
        raise ValueError(f"{label} is too long.")
    if re.search(r"[\x00-\x1f<>]", v):
        raise ValueError(f"{label} contains characters that are not allowed.")
    return v
