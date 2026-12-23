"""Suggest claim fields from a quoted sentence, using plain rules (no AI, no network).

This removes the slowest part of reviewing: translating prose into structured fields. Every value is only a
SUGGESTION shown in editable boxes; a reviewer still confirms the claim. Where the text is ambiguous the field is
left empty with a note, never guessed.
"""
from __future__ import annotations

import re

KEY_WORDS = ("key agreement", "key establishment", "key exchange", "key encapsulation", "ml-kem", "mlkem", "kyber",
             "hybrid key", "x25519mlkem", "kem")
SIG_WORDS = ("digital signature", "signature", "ml-dsa", "mldsa", "dilithium", "slh-dsa", "sphincs", "falcon",
             "signing")
CERT_WORDS = ("certificate", "x.509", "pki")
NEGATIVE = ("not supported", "does not support", "do not support", "no support", "unsupported", "not available",
            "not covered", "excluded", "will not", "cannot", "is not", "are not", "not yet")
PROTOCOL_VERSIONS = re.compile(r"\b(?:tls|ssl|dtls|http|ssh|openssl|ipsec|ikev|x\.)\s*v?\d+(?:\.\d+)*", re.I)
VER = r"v?(\d+(?:\.\d+)*)"


def _has(text, words):
    return [w for w in words if re.search(r"(?<![a-z])" + re.escape(w) + r"s?(?![a-z])", text)]


def _next_exclusive(v: str) -> str:
    parts = v.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def suggest_version(text: str) -> tuple[str, str]:
    t = PROTOCOL_VERSIONS.sub(" ", text.lower())
    m = re.search(rf"(?:versions?|releases?|from)\s+{VER}\s*(?:through|thru|to|-|–)\s*{VER}", t)
    if m:
        return f">={m.group(1)},<{_next_exclusive(m.group(2))}", \
            f"range {m.group(1)} through {m.group(2)} (upper limit written as below {_next_exclusive(m.group(2))})"
    m = re.search(rf"{VER}\s*(?:or later|and later|or newer|and newer|or above|and above|\+)", t)
    if m:
        return f">={m.group(1)}", f"'{m.group(1)} or later'"
    m = re.search(rf"(?:before|prior to|earlier than|older than|below)\s+{VER}", t)
    if m:
        return f"<{m.group(1)}", f"'before {m.group(1)}'"
    m = re.search(r"\b(\d+)\.(?:x|\*)\b", t)
    if m:
        return f"{m.group(1)}.x", f"'{m.group(1)}.x' means any release in that line"
    found = []
    for v in re.findall(r"\bv?(\d+\.\d+(?:\.\d+)*)\b", t):
        if int(v.split(".")[0]) < 1900 and v not in found:
            found.append(v)
    if len(found) == 1:
        return found[0], f"the version {found[0]} (patch releases included)"
    if len(found) > 1:
        return "|".join(found), "several versions are mentioned; check this is what the document means"
    return "", "no version found in the quote"


def suggest_fields(quote: str, known_products: list[str] | None = None) -> dict:
    """Return {field: {'value': str, 'why': str}} for fields we can propose, plus 'notes' for ambiguity."""
    text = " ".join((quote or "").split())
    low = text.lower()
    out: dict = {}
    notes: list[str] = []

    # purpose
    hits = {"key_establishment": _has(low, KEY_WORDS), "digital_signature": _has(low, SIG_WORDS),
            "certificate": _has(low, CERT_WORDS)}
    present = [k for k, v in hits.items() if v]
    if len(present) == 1:
        out["purpose"] = {"value": present[0], "why": f"mentions '{hits[present[0]][0]}'"}
    elif len(present) > 1:
        notes.append("The quote covers more than one purpose (" + ", ".join(present) +
                     "). Record one claim per purpose so each can be checked separately.")

    # deployment: strip on-prem phrases first because 'self-hosted' contains 'hosted'
    onprem = re.compile(r"on[- ]?premises?|on[- ]?prem\b|self[- ]hosted|customer[- ]hosted|on-site")
    has_on = bool(onprem.search(low))
    rest = onprem.sub(" ", low)
    has_host = bool(re.search(r"\bhosted\b|\bsaas\b|\bcloud\b|vendor[- ]hosted|managed service", rest))
    if has_on and not has_host:
        out["deployment"] = {"value": "on_premises", "why": "mentions on-premises / self-hosted"}
    elif has_host and not has_on:
        out["deployment"] = {"value": "hosted", "why": "mentions hosted / SaaS / cloud"}
    elif has_on and has_host:
        notes.append("Both on-premises and hosted deployments are mentioned. Pick the one this claim is about, or "
                     "record two claims.")

    # version
    v, why = suggest_version(text)
    if v:
        out["version_spec"] = {"value": v, "why": why}

    # statement type
    neg = [w for w in NEGATIVE if w in low]
    if neg:
        out["claim_type"] = {"value": "excludes", "why": f"wording like '{neg[0]}'"}
        notes.append("This reads like an exclusion. Check carefully: only mark it 'excludes' if the document says "
                     "this exact scope is NOT covered.")

    # plan / edition / region
    m = re.search(r"\b([a-z][a-z0-9-]+)\s+(plan|tier)\b", low)
    if m and m.group(1) not in ("the", "this", "that", "our", "your", "a", "an", "any", "each", "same", "its"):
        out["plan"] = {"value": m.group(1), "why": f"'{m.group(0)}'"}
    m = re.search(r"\b([a-z][a-z0-9-]+)\s+edition\b", low)
    if m and m.group(1) not in ("the", "this", "that", "our", "your", "a", "an", "any", "each", "same", "its"):
        out["edition"] = {"value": m.group(1), "why": f"'{m.group(0)}'"}
    regs = sorted(set(re.findall(r"\b(?:eu|us|ap|sa|ca|me|af|uk)-[a-z]+(?:-\d+)?\b", low)))
    if len(regs) == 1:
        out["region"] = {"value": regs[0], "why": f"region code {regs[0]}"}
    elif len(regs) > 1:
        out["region"] = {"value": "|".join(regs), "why": "several region codes are mentioned"}

    # product
    if known_products:
        found = [p for p in known_products if p and p.lower() in low]
        if len(found) == 1:
            out["product"] = {"value": found[0], "why": "name matches a product in your inventory"}
        elif len(found) > 1:
            notes.append("More than one of your products is named: " + ", ".join(found))

    out["notes"] = notes
    return out
