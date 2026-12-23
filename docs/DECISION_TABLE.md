# Claim-matching decision table

Per claim, per scope field (`version, deployment, edition, region, plan, config`):

| Claim value | Asset value | Result |
|---|---|---|
| blank | anything | `unknown` (rule R1: a claim that states no scope is not stretched over everything) |
| `any` / `all` | anything | `agree` |
| stated | blank | `unknown` |
| version spec | unparseable version (e.g. "six") | `unknown` (goes to a human) |
| stated | compatible | `agree` |
| stated | not compatible | `differ` |

Claim scope = `mismatch` if any field `differ`s, `full` if all `agree`, else `partial`.
Claims for another vendor/product are `other_product`; for another purpose, `other_purpose` (shown, never applied).

Per asset + purpose, evaluated in this order (first match wins):

| # | Condition (non-expired claims unless stated) | Documentation status |
|---|---|---|
| 1 | `supports` full AND `excludes` full | `conflicting` |
| 2 | `excludes` full | `documented_unsupported` |
| 3 | `supports` full | `documented_supported` |
| 4 | a full match exists but is expired / superseded / undated / past support end | `stale` |
| 5 | `supports` partial | `partial` |
| 6 | otherwise | `unverified` (gap: no_evidence, wrong_purpose_only or scope_mismatch) |

Approval boundary: `approved` is accepted only when status is `documented_supported`, by a reviewer/admin, with a
rationale and evidence IDs that are in the matching set. `exception` needs a future expiry. `needs_evidence` is always allowed.
A decision is `reopened` when its stored fingerprint no longer equals the current one.
