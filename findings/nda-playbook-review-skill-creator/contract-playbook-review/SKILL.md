---
name: contract-playbook-review
description: Review a contract document (NDA, MSA, DPA, license, or similar) against a structured deviation-policy "playbook" distributed as a multi-sheet Excel workbook (typically Metadata, Sources, Clauses, and an Output_Schema sheet), and emit a clause-by-clause structured review as JSON. Use when given a contract file plus a playbook/policy workbook and asked to review, redline, flag deviations, or assess risk clause-by-clause, especially when the output must be machine-checkable JSON with verbatim excerpts and per-clause status/action fields.
---

# Contract Playbook Review

Turn a rules-workbook ("playbook") + a contract document into a per-clause
JSON review. The hard part is never the file I/O — it's (a) recognizing
whether a playbook clause is *present* in the contract even when the wording
differs from the playbook's label, and (b) picking the right outcome/action
from the playbook's own semantics instead of a generic pass/fail guess.

## Workflow

1. **Load the playbook.** Sheet names vary by playbook author, but the shape
   is consistent: one sheet of workbook-level metadata (often `Field`/`Value`
   pairs), one sheet of cited sources, one sheet of clause rules (one row per
   rule, in the order output must follow), and often an `Output_Schema` sheet
   that is the ground truth for field names/types/enums — read it before
   writing any output, don't assume the schema from the task prompt alone.
   Use `scripts/load_playbook.py <file.xlsx>` to dump every sheet to JSON
   (Field/Value sheets become a dict; everything else becomes a list of
   row-dicts in original row order). Inspect column names per playbook — they
   are not fixed across playbooks (e.g. `key`/`clause_id`, `rule`/`policy`).

2. **Read the contract text once, in full.** Do not grep for the playbook's
   clause *label* — labels are the playbook author's shorthand, not required
   contract vocabulary. A "standstill" clause may never use the word
   "standstill"; a "return or destruction" clause may be phrased as
   "shall promptly return or destroy". Read each clause row's `rule`/policy
   text to understand what substantive obligation would satisfy or violate
   it, then locate the contract section that actually does that work.

3. **Decide `found` per clause.** `found` means the contract contains a
   provision that addresses the same subject matter as the playbook rule —
   not that it uses matching keywords, and not that it satisfies the rule.
   A clause can be `found: true` and still violate the rule (e.g. present but
   over the cap). A clause is `found: false` only when the contract is
   silent on that subject entirely.

4. **Decide `status`/`action` from the rule's own semantics, not a fixed
   table.** Playbook rows encode their own decision logic; read it row by
   row instead of assuming a global rule_type vocabulary. Recurring shapes
   you will see, and how to reason about each:
   - **Cap/ceiling rules** (e.g. "must be at most N months/years"): compare
     the contract's actual value to the cap. Within cap -> ok. Over cap ->
     usually `risk` (negotiable — request a reduction), not `reject`, unless
     the playbook explicitly frames overage as a dealbreaker.
   - **Required-absence rules** ("must NOT contain X" / forbidden phrases):
     check whether the contract's language does the forbidden thing in
     substance (paraphrases count), not literal string match.
   - **Required-features rules** ("must contain features A and B"): treat
     each listed feature as its own sub-check; missing even one required
     feature is a violation of that row.
   - **Whitelist/enumeration rules** ("must be one of X, Y, Z"): extract the
     actual contract value and check set membership.
   - **Conditional rules** ("if present, must satisfy cap/feature; optional
     otherwise"): if the contract never raises the topic at all, that is
     often `ok`/no-action (optional clause absent is not a deviation) —
     check the specific row's own conditional language before defaulting to
     `risk` for an absent-but-optional clause.
   - Map the determined outcome to whichever `action_if_*` column the
     playbook row actually populates (e.g. `action_if_ok`,
     `action_if_violated`, `action_if_present`, `action_if_unilateral`,
     `action_if_too_long`). Never invent an action value that is not present
     in that row's own action columns.
   - Reserve `reject` for true dealbreakers the playbook signals as
     non-negotiable. Most negotiable deviations are `risk`; overusing
     `reject` for ordinary negotiable points is a common failure mode.

5. **Excerpts must be verbatim and bounded.** Copy-paste the exact
   contract substring (character-for-character, including original
   punctuation/casing) that grounds the finding — do not paraphrase, do not
   reflow whitespace. Respect the Output_Schema's max length (400 chars is a
   common convention if none is stated). Use `""` (empty string) when
   `found` is false, never a paraphrase or "N/A".

6. **Emit exactly one output entry per playbook clause row, in the
   playbook's row order.** Do not add clauses the playbook doesn't ask
   about; do not skip a row because the contract is silent on it (silence is
   itself a finding — usually `found: false`). Give every entry a one-sentence,
   non-empty `rationale` that names the specific contract language (or its
   absence) driving the status.

7. **Output must be raw JSON matching the Output_Schema field names/types
   exactly** — no markdown code fences, no commentary before/after, no
   extra or renamed fields. If an `Output_Schema` sheet exists, treat its
   `field`/`type`/`allowed_values` columns as authoritative over any
   generic assumption (including the field names used above, which are a
   common but not universal convention).

## Common pitfalls

- Matching on the playbook's clause *label* instead of its *rule text* —
  the contract will almost never repeat the playbook's own phrasing.
- Treating "not found by keyword search" as equivalent to "found: false" —
  always read the surrounding contract section for a substantive match
  before concluding a clause is absent.
- Defaulting absent-but-optional clauses to `risk` instead of checking
  whether the specific row treats absence as acceptable.
- Copying a paraphrase or reconstructed sentence into `excerpt` instead of
  the literal contract substring — this fails verbatim-match grading.
- Reusing an `action_if_*` value from a different row/rule, or inventing a
  new action string, instead of using the value already present on that
  clause's own row.
- Skipping, reordering, or duplicating clause rows in the output.

## Script

`scripts/load_playbook.py <playbook.xlsx> [--sheet NAME]` — dumps every
sheet of the workbook to JSON so playbook rules can be reasoned about as
plain dicts instead of re-deriving openpyxl boilerplate each time. Requires
`openpyxl` (already present in most contract-review task sandboxes).
