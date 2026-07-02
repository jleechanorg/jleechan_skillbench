# Cheminformatics Reference

Table of contents: [Extracting a molecule pool](#extracting-a-molecule-pool) |
[PubChem PUG REST details](#pubchem-pug-rest-details) |
[Fingerprint choices](#fingerprint-choices) |
[Similarity metric choices](#similarity-metric-choices) |
[Common pitfalls](#common-pitfalls)

## Extracting a molecule pool

Molecule pools show up in many source formats; extract identifiers first, then resolve:

- **PDF**: use `pdfplumber` or `pypdf` to pull text, then split into candidate
  names (one per line, or comma/semicolon separated). Chemical names in PDFs
  are frequently comma-separated lists or numbered/bulleted lists — inspect the
  raw extracted text before assuming a delimiter.
- **CSV/TSV/Excel**: read with `pandas`; look for a column named `name`,
  `compound`, `chemical`, or similar. If a `SMILES` column already exists,
  skip name resolution entirely and parse directly with `Chem.MolFromSmiles`.
- **SDF**: use `Chem.SDMolSupplier(path)` — this yields Mol objects directly
  (already-parsed structures with 3D/2D coords and properties), no name
  resolution needed.
- **Plain text / free-form**: split on newlines, strip numbering/bullets, and
  resolve each remaining token as an identifier.

Always keep the original display name paired with its resolved Mol (e.g. a
list of `(name, mol)` tuples) so results can be reported by name, not by
lookup order.

## PubChem PUG REST details

Base pattern for name -> property lookup:

```
https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/<urlencoded name>/property/<PropertyList>/TXT
```

Useful `PropertyList` values: `IsomericSMILES` (preserves stereochemistry —
prefer this over `CanonicalSMILES` when chirality matters), `CanonicalSMILES`,
`InChI`, `InChIKey`, `MolecularFormula`, `IUPACName`.

Also usable: `.../compound/name/<name>/cids/TXT` to get a PubChem CID first,
then `.../compound/cid/<cid>/property/...` — useful when you need to
disambiguate a name that PubChem resolves to multiple CIDs.

Behavior notes:
- Unknown/misspelled names return HTTP 404 — treat as "unresolved", not a
  hard error; log and continue, don't crash a whole batch job over one name.
- PubChem rate-limits aggressive traffic (roughly 5 requests/sec, stricter
  bursts blocked); add small delays or caching when resolving large pools.
- Only chemical **names** (common, IUPAC, brand names, some synonyms) go
  through the `name` endpoint. CAS numbers usually also work via `name`.
  For SMILES/InChI already in hand, skip PubChem — parse locally with RDKit.

Fallback resolvers if PubChem has no hit (rare, but real):
- **OPSIN** (Open Parser for Systematic IUPAC Nomenclature) — good for strict
  systematic IUPAC names PubChem's fuzzy matcher doesn't recognize.
- **NCI CACTUS** resolver (`https://cactus.nci.nih.gov/chemical/structure/<name>/smiles`)
  — a secondary public name-to-structure service.

## Fingerprint choices

| fp_type | RDKit call | Typical use |
|---|---|---|
| `morgan` (default) | `AllChem.GetMorganFingerprintAsBitVect(mol, radius, nBits, useChirality=...)` | General similarity, screening, clustering. `radius=2` is the ECFP4-equivalent convention. |
| `maccs` | `MACCSkeys.GenMACCSKeys(mol)` | Fast, coarse pre-filtering; 166 fixed structural keys, no radius/bits params. |
| `rdkit` | `Chem.RDKFingerprint(mol)` | Path-based, more substructure-sensitive than Morgan. |

`useChirality=True` on Morgan fingerprints makes enantiomers/diastereomers
score as less similar (or non-identical) instead of collapsing to the same
fingerprint — required whenever a task says "include chirality" or when the
domain (drugs, natural products) makes stereochemistry pharmacologically
meaningful.

## Similarity metric choices

All computed via `rdkit.DataStructs`, taking two same-type fingerprints:

- `TanimotoSimilarity` (default/standard) — intersection over union of set
  bits; the conventional metric whenever a task just says "similarity".
- `DiceSimilarity` — similar shape, weights matches slightly differently;
  used when a task explicitly asks for Dice.
- `CosineSimilarity` — vector cosine over bit vectors.

`DataStructs.BulkTanimotoSimilarity(fp, fp_list)` computes one-vs-many in a
single call and is faster than looping `TanimotoSimilarity` per pair for large
pools (hundreds+ molecules).

## Common pitfalls

- **Silent parse failures**: `Chem.MolFromSmiles` returns `None` on invalid
  input instead of raising. Always check for `None` before fingerprinting —
  skip and log rather than letting a `None` propagate into a crash.
- **Noisy stderr**: RDKit prints a parse-error line to stderr every time
  `MolFromSmiles`/`MolFromInchi` fails to parse. This is routine when probing
  "is this identifier already a SMILES?" — silence it once with
  `from rdkit import RDLogger; RDLogger.DisableLog("rdApp.*")` rather than
  treating the printed errors as real failures.
- **Canonicalization**: two different SMILES strings can represent the same
  molecule. Compare via fingerprints/InChIKey, not raw SMILES string equality.
  Use `Chem.MolToSmiles(mol, isomericSmiles=True)` to get a canonical form for
  display/dedup.
- **Salts and mixtures**: a resolved structure may include a counter-ion
  (e.g. a sodium salt, `.` separated components in SMILES). For similarity
  work, consider stripping to the largest fragment via
  `rdkit.Chem.SaltRemover` if the task cares about the parent compound only.
- **Tie-breaking on equal scores**: floating-point similarity ties are
  common with small fingerprints/pools. Always apply an explicit, stated
  secondary sort key (commonly alphabetical by name) so output order is
  reproducible — do not rely on whatever order the pool happened to be
  processed in.
