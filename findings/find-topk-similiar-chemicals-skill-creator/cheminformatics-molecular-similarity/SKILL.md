---
name: cheminformatics-molecular-similarity
description: Resolve chemical identifiers (common names, IUPAC names, CAS numbers) to molecular structures via PubChem or RDKit, generate molecular fingerprints (Morgan/ECFP, MACCS, RDKit path-based), score similarity (Tanimoto, Dice, Cosine), and rank a pool of molecules by similarity to a target. Use whenever a task involves chemical name-to-structure lookup, SMILES/SDF/InChI parsing, fingerprint-based similarity or near-duplicate search, virtual-screening-style ranking, or building a top-k similar molecules list from a pool of compounds sourced from a PDF, CSV, SDF, or spreadsheet. Do not hand-write or hardcode a name-to-SMILES mapping — always resolve structures programmatically through PubChem/RDKit.
---

# Cheminformatics Molecular Similarity

## Workflow

1. **Extract the molecule pool's identifiers** from the source file (PDF text,
   CSV column, SDF records, etc). See `references/reference.md` §Extracting a
   molecule pool for format-specific extraction patterns.

2. **Resolve every identifier to a structure** — never hand-map names to
   SMILES. Use `scripts/resolve_structure.py`:

   ```python
   from resolve_structure import resolve_to_mol

   mol, canonical_smiles, source = resolve_to_mol("aspirin")
   # source is "pubchem", "literal-smiles" (input was already SMILES/InChI),
   # or "unresolved" (skip this entry, don't crash the batch)
   ```

   This queries PubChem PUG REST for names, with retry/backoff and an
   in-memory cache, and short-circuits to a local RDKit parse when the input
   is already a SMILES or InChI string. See `references/reference.md`
   §PubChem PUG REST details for the API shape, rate limits, and fallback
   resolvers (OPSIN, NCI CACTUS) for the rare name PubChem can't match.

3. **Generate fingerprints and score similarity** with
   `scripts/fingerprint_similarity.py`. Fingerprint type and similarity metric
   are parameters, not hardcoded choices — default to Morgan
   (`radius=2`, `useChirality=True`) + Tanimoto unless the task specifies
   otherwise (e.g. MACCS keys, Dice similarity):

   ```python
   from fingerprint_similarity import rank_by_similarity

   ranked = rank_by_similarity(
       target_mol,
       pool,                  # list[(name, Mol_or_None)]
       top_k=5,
       fp_type="morgan",      # "morgan" | "maccs" | "rdkit"
       metric="tanimoto",     # "tanimoto" | "dice" | "cosine"
       fp_kwargs={"radius": 2, "n_bits": 2048, "use_chirality": True},
   )
   # -> [(name, score), ...] sorted descending by score,
   #    ties broken alphabetically by name
   ```

   Entries whose `mol` is `None` (unresolved identifiers) are skipped
   automatically rather than scored as zero.

4. **Assemble the final answer** in whatever shape the task requires (a
   function returning a list of names, a list of `(name, score)` pairs, a
   DataFrame, etc). Re-verify the exact required tie-break rule and output
   type against the task spec — the script's default (descending score, then
   ascending name) is a common convention, not a universal one.

## Generalizing beyond one task

This workflow is the same shape for related cheminformatics requests:

- **Different fingerprint/metric** (e.g. "use MACCS keys and Dice similarity"
  instead of Morgan+Tanimoto): pass different `fp_type`/`metric` values, no
  new code needed.
- **Diversity picking / clustering** instead of top-k-to-a-target: reuse
  `get_fingerprint` for all molecules, then feed the fingerprint list into
  `rdkit.SimDivFilters.MaxMinPicker` or hierarchical clustering — the
  resolution and fingerprinting steps are identical.
- **Substructure or exact-match search**: skip the fingerprint/similarity
  steps and use `mol.HasSubstructMatch(pattern)` or InChIKey equality on the
  same resolved Mol objects.
- **Batch property lookup** (molecular weight, logP, formula): resolve the
  same way, then read `Descriptors.*` off each Mol instead of fingerprinting.

## Reference material

- `references/reference.md` — molecule-pool extraction patterns by file
  format, full PubChem PUG REST API notes and fallback resolvers, a
  fingerprint/metric comparison table, and common pitfalls (silent parse
  failures, noisy RDKit stderr logging, canonicalization, salts/mixtures,
  tie-breaking). Read this before implementing anything non-default.

## Scripts

- `scripts/resolve_structure.py` — `resolve_to_mol(identifier)` /
  `resolve_to_smiles(identifier)`; also runnable as a CLI for quick checks:
  `python3 scripts/resolve_structure.py "aspirin" "caffeine"`.
- `scripts/fingerprint_similarity.py` — `get_fingerprint(mol, fp_type=...)`,
  `similarity(fp_a, fp_b, metric=...)`, and `rank_by_similarity(target_mol,
  pool, top_k=..., fp_type=..., metric=..., fp_kwargs=...)`.

Both scripts require `rdkit` (`pip install rdkit`); `resolve_structure.py`
additionally needs network access to PubChem.
