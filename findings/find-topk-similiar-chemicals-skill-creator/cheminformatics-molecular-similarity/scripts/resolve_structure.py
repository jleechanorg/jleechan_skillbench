#!/usr/bin/env python3
"""Resolve a chemical identifier (common name, IUPAC name, CAS number, or SMILES)
to a canonical isomeric SMILES string and an RDKit Mol object.

Never hardcode a name->SMILES table. Always resolve through PubChem (primary)
with an in-memory cache to avoid refetching the same name, and a local RDKit
parse fallback for inputs that are already SMILES/InChI.

Usage as a library:
    from resolve_structure import resolve_to_mol
    mol, smiles, source = resolve_to_mol("aspirin")

Usage as a CLI (one identifier per line on stdin, or as argv):
    python3 resolve_structure.py "aspirin" "caffeine" "CCO"
"""
from __future__ import annotations

import sys
import time
import urllib.parse
import urllib.request
from functools import lru_cache

from rdkit import Chem, RDLogger

# RDKit logs a parse error to stderr every time MolFromSmiles fails, which is
# expected/routine here (most identifiers are names, not SMILES). Silence it.
RDLogger.DisableLog("rdApp.*")

PUBCHEM_PROPERTY_URL = (
    "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{name}/"
    "property/IsomericSMILES/TXT"
)


def _fetch_pubchem_smiles(name: str, timeout: float = 10.0, retries: int = 3) -> str | None:
    """Query PubChem PUG REST for the isomeric SMILES of a compound name.

    Returns None (does not raise) if the name is not found after retries, so
    callers can fall back to other resolution strategies.
    """
    url = PUBCHEM_PROPERTY_URL.format(name=urllib.parse.quote(name))
    last_err = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.read().decode("utf-8").strip()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None  # not found; no point retrying
            last_err = e
        except Exception as e:  # network hiccup, timeout, etc.
            last_err = e
        time.sleep(0.5 * (attempt + 1))  # simple backoff before retry
    print(f"warning: PubChem lookup failed for {name!r}: {last_err}", file=sys.stderr)
    return None


@lru_cache(maxsize=2048)
def resolve_to_smiles(identifier: str) -> tuple[str | None, str]:
    """Resolve any chemical identifier to a canonical isomeric SMILES.

    Returns (smiles_or_none, source) where source is one of:
      "literal-smiles" - the identifier already parsed as SMILES/InChI
      "pubchem"        - resolved via PubChem PUG REST
      "unresolved"      - could not be resolved by any method
    """
    identifier = identifier.strip()

    # If it already parses as a structure (SMILES or InChI), trust it directly
    # instead of round-tripping through PubChem.
    mol = Chem.MolFromSmiles(identifier)
    if mol is None and identifier.upper().startswith("INCHI="):
        mol = Chem.MolFromInchi(identifier)
    if mol is not None:
        return Chem.MolToSmiles(mol, isomericSmiles=True), "literal-smiles"

    raw_smiles = _fetch_pubchem_smiles(identifier)
    if raw_smiles:
        mol = Chem.MolFromSmiles(raw_smiles)
        if mol is not None:
            return Chem.MolToSmiles(mol, isomericSmiles=True), "pubchem"

    return None, "unresolved"


def resolve_to_mol(identifier: str) -> tuple["Chem.Mol | None", str | None, str]:
    """Convenience wrapper returning (Mol, canonical_smiles, source)."""
    smiles, source = resolve_to_smiles(identifier)
    if smiles is None:
        return None, None, source
    return Chem.MolFromSmiles(smiles), smiles, source


if __name__ == "__main__":
    names = sys.argv[1:] or [line.strip() for line in sys.stdin if line.strip()]
    for name in names:
        mol, smiles, source = resolve_to_mol(name)
        status = "OK" if mol is not None else "FAILED"
        print(f"{status}\t{name}\t{smiles}\t{source}")
