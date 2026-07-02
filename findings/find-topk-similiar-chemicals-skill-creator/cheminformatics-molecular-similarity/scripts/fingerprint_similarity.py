#!/usr/bin/env python3
"""Fingerprint generation, similarity scoring, and top-k ranking for molecules.

Generalizes beyond any single (fingerprint, metric) pair: callers choose the
fingerprint type and similarity metric as parameters instead of the code
hardcoding "Morgan + Tanimoto". Defaults match the most common cheminformatics
convention (Morgan/ECFP4-equivalent, radius=2, 2048 bits, Tanimoto), which is
what most tasks asking for "similar molecules" mean unless stated otherwise.

Typical use:
    from fingerprint_similarity import get_fingerprint, similarity, rank_by_similarity

    target_mol = Chem.MolFromSmiles(target_smiles)
    ranked = rank_by_similarity(target_mol, pool)  # pool: list[(name, Mol)]
"""
from __future__ import annotations

from rdkit import Chem, DataStructs
from rdkit.Chem import AllChem, MACCSkeys

# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------
# Supported fp_type values and when to reach for them:
#   "morgan" (default) - circular/ECFP-style; general-purpose similarity,
#                         virtual screening, clustering. Params: radius, n_bits,
#                         use_chirality.
#   "maccs"             - 166 structural keys; fast, coarse-grained similarity.
#   "rdkit"             - path-based fingerprint (RDKFingerprint); good for
#                         substructure-flavored similarity.
# Add new types by extending _FP_BUILDERS; every caller keeps working.


def _build_morgan(mol: Chem.Mol, radius: int = 2, n_bits: int = 2048,
                   use_chirality: bool = True):
    return AllChem.GetMorganFingerprintAsBitVect(
        mol, radius=radius, nBits=n_bits, useChirality=use_chirality
    )


def _build_maccs(mol: Chem.Mol, **_ignored):
    return MACCSkeys.GenMACCSKeys(mol)


def _build_rdkit_fp(mol: Chem.Mol, **_ignored):
    return Chem.RDKFingerprint(mol)


_FP_BUILDERS = {
    "morgan": _build_morgan,
    "maccs": _build_maccs,
    "rdkit": _build_rdkit_fp,
}


def get_fingerprint(mol: Chem.Mol, fp_type: str = "morgan", **kwargs):
    """Build a fingerprint bit vector for `mol`. See _FP_BUILDERS for fp_type options."""
    try:
        builder = _FP_BUILDERS[fp_type]
    except KeyError:
        raise ValueError(f"Unknown fp_type {fp_type!r}; choose from {list(_FP_BUILDERS)}")
    return builder(mol, **kwargs)


# ---------------------------------------------------------------------------
# Similarity metrics
# ---------------------------------------------------------------------------
# Tanimoto is the de facto standard for bit-vector fingerprint similarity
# (this is what "Tanimoto similarity" tasks mean). Dice and Cosine are common
# alternatives some tasks/papers request instead.
_METRICS = {
    "tanimoto": DataStructs.TanimotoSimilarity,
    "dice": DataStructs.DiceSimilarity,
    "cosine": DataStructs.CosineSimilarity,
}


def similarity(fp_a, fp_b, metric: str = "tanimoto") -> float:
    """Compute similarity between two fingerprints of the same type."""
    try:
        metric_fn = _METRICS[metric]
    except KeyError:
        raise ValueError(f"Unknown metric {metric!r}; choose from {list(_METRICS)}")
    return metric_fn(fp_a, fp_b)


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

def rank_by_similarity(
    target_mol: Chem.Mol,
    pool: list[tuple[str, Chem.Mol]],
    top_k: int | None = None,
    fp_type: str = "morgan",
    metric: str = "tanimoto",
    fp_kwargs: dict | None = None,
) -> list[tuple[str, float]]:
    """Rank `pool` molecules by similarity to `target_mol`.

    Args:
        target_mol: the query RDKit Mol.
        pool: list of (name, Mol) pairs (Mol may be None for unresolved
              entries; those are silently skipped, not scored as 0).
        top_k: if given, return only the top_k results.
        fp_type / metric: see get_fingerprint / similarity above.
        fp_kwargs: extra kwargs forwarded to the fingerprint builder
              (e.g. {"radius": 3, "n_bits": 1024, "use_chirality": True}).

    Returns:
        List of (name, score) sorted descending by score; ties broken by
        name ascending (alphabetical) for a deterministic, reproducible order.
        This tie-break is a common default — confirm against the task's
        exact spec, since some tasks may want stable input-order ties instead.
    """
    fp_kwargs = fp_kwargs or {}
    target_fp = get_fingerprint(target_mol, fp_type=fp_type, **fp_kwargs)

    scored = []
    for name, mol in pool:
        if mol is None:
            continue
        fp = get_fingerprint(mol, fp_type=fp_type, **fp_kwargs)
        score = similarity(target_fp, fp, metric=metric)
        scored.append((name, score))

    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:top_k] if top_k is not None else scored
