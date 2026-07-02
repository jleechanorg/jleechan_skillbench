"""
Top-K similar chemicals finder.

Given a target chemical name and a PDF containing a pool of chemical names,
this module:
  1. Extracts the molecule name list from the PDF (one name per line).
  2. Resolves each chemical name to a molecular structure (SMILES) by
     querying PubChem programmatically (via PubChemPy) -- no hardcoded
     name -> SMILES mapping is used.
  3. Computes Morgan fingerprints (radius=2, chirality-aware) for the
     target and every resolved pool molecule.
  4. Ranks pool molecules by Tanimoto similarity to the target, breaking
     ties alphabetically by name (ascending), and returns the top_k.
"""

import time

# Simple in-process caches so repeated lookups of the same name (e.g. the
# target name appearing again, or the function being called multiple times
# in the same process) don't re-hit the network unnecessarily.
_SMILES_CACHE = {}
_FP_CACHE = {}


def _get_pdf_molecule_names(pdf_path):
    """Extract chemical names from the molecule-pool PDF.

    The PDF is a simple list with one chemical name per text line, so we
    just extract text per page and split on newlines.
    """
    import pdfplumber

    names = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            for line in text.split("\n"):
                line = line.strip()
                if line:
                    names.append(line)
    return names


def _resolve_name_to_smiles(name, max_retries=3, retry_delay=1.5):
    """Resolve a chemical name to an isomeric SMILES string via PubChem.

    Uses PubChemPy (PUG-REST under the hood). Returns None if the name
    cannot be resolved after retries.
    """
    key = name.strip().lower()
    if key in _SMILES_CACHE:
        return _SMILES_CACHE[key]

    import pubchempy as pcp

    smiles = None
    last_exc = None
    for attempt in range(max_retries):
        try:
            compounds = pcp.get_compounds(name, "name")
            if compounds:
                compound = compounds[0]
                # Prefer isomeric SMILES to preserve stereochemistry/chirality.
                smiles = getattr(compound, "isomeric_smiles", None) or getattr(
                    compound, "canonical_smiles", None
                )
            break
        except Exception as exc:  # network hiccups / PUG-REST throttling
            last_exc = exc
            time.sleep(retry_delay)
    else:
        smiles = None

    if smiles is None and last_exc is not None:
        # Exhausted retries with only exceptions and no successful lookup.
        pass

    _SMILES_CACHE[key] = smiles
    return smiles


def _mol_and_fingerprint(name):
    """Resolve a name to an RDKit Mol + Morgan fingerprint (cached)."""
    key = name.strip().lower()
    if key in _FP_CACHE:
        return _FP_CACHE[key]

    from rdkit import Chem
    from rdkit.Chem import AllChem

    smiles = _resolve_name_to_smiles(name)
    if not smiles:
        _FP_CACHE[key] = None
        return None

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        _FP_CACHE[key] = None
        return None

    fp = AllChem.GetMorganFingerprintAsBitVect(
        mol, radius=2, nBits=2048, useChirality=True
    )
    _FP_CACHE[key] = fp
    return fp


def topk_tanimoto_similarity_molecules(target_molecule_name, molecule_pool_filepath, top_k):
    """Find the top_k chemicals in the pool PDF most similar to the target.

    Args:
        target_molecule_name: chemical name to compare against (e.g. "Glucose").
        molecule_pool_filepath: path to a PDF listing candidate chemical names.
        top_k: number of top results to return.

    Returns:
        A list of (name, similarity) tuples, sorted by descending Tanimoto
        similarity (Morgan fingerprints, radius=2, chirality-aware), with
        alphabetical ordering (ascending) used to break ties. Length is
        min(top_k, number of pool molecules successfully resolved).
    """
    target_fp = _mol_and_fingerprint(target_molecule_name)
    if target_fp is None:
        raise ValueError(
            f"Could not resolve target molecule '{target_molecule_name}' "
            "to a chemical structure via PubChem."
        )

    pool_names = _get_pdf_molecule_names(molecule_pool_filepath)

    from rdkit import DataStructs

    results = []
    for name in pool_names:
        fp = _mol_and_fingerprint(name)
        if fp is None:
            continue
        similarity = DataStructs.TanimotoSimilarity(target_fp, fp)
        results.append((name, similarity))

    results.sort(key=lambda item: (-item[1], item[0]))

    return results[:top_k]


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "Glucose"
    pool_path = sys.argv[2] if len(sys.argv) > 2 else "molecules.pdf"
    k = int(sys.argv[3]) if len(sys.argv) > 3 else 5

    top = topk_tanimoto_similarity_molecules(target, pool_path, k)
    for rank, (name, sim) in enumerate(top, 1):
        print(f"{rank}. {name}: {sim:.4f}")
