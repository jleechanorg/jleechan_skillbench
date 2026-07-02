"""Generic multi-resource feasibility and placement-scoring helpers for online
cluster/resource schedulers (GPU clusters, VM placement, pod scheduling, etc.).

Data shapes are deliberately generic dicts, not task-specific fields:

    job = {
        "id": "job-1",
        "type_requirements": {"gpu_type": "A100"},   # categorical constraints
        "resources": {"gpu_slots": 2, "cpu": 4, "mem": 16},  # scalar needs
    }

    machine = {
        "id": "m-1",
        "types": {"gpu_type": "A100"},               # what this machine offers
        "free": {"gpu_slots": 2, "cpu": 8, "mem": 32},  # current free capacity
        "capacity": {"gpu_slots": 4, "cpu": 16, "mem": 64},  # total capacity
    }

Use the same key names as your task's observation, or remap into this shape
before calling these helpers.
"""

from copy import deepcopy


def feasible(machine, job):
    """True if `machine` can satisfy every categorical and scalar requirement of `job`."""
    types = machine.get("types", {})
    for key, required in job.get("type_requirements", {}).items():
        if types.get(key) != required:
            return False

    free = machine.get("free", {})
    for key, needed in job.get("resources", {}).items():
        if free.get(key, 0) < needed:
            return False

    return True


def find_feasible_machines(job, machines):
    """machines: dict of machine_id -> machine. Returns list of feasible machine_ids."""
    return [mid for mid, m in machines.items() if feasible(m, job)]


def apply_allocation(machine, job):
    """Return a new machine dict with `job`'s resources subtracted from `free`.
    Does not mutate the input — call this to simulate "what would free capacity
    look like after placing this job" before committing to a choice.
    """
    m = deepcopy(machine)
    free = m.setdefault("free", {})
    for key, needed in job.get("resources", {}).items():
        free[key] = free.get(key, 0) - needed
    return m


def fragmentation_score(free_after, typical_job_shape):
    """Lower is better. Penalizes leftover capacity that is nonzero but too small
    in some dimension to fit a "typical" future job shape — i.e. a stranded sliver
    that this placement would create. `typical_job_shape` is a resources dict
    representing the expected/median job size for the current workload mix
    (derive it from the pending queue or historical job sizes; do not hardcode).
    """
    score = 0.0
    for key, leftover in free_after.items():
        needed = typical_job_shape.get(key, 0)
        if leftover <= 0 or needed <= 0:
            continue
        if leftover < needed:
            score += needed - leftover
    return score


def consolidation_bonus(machine_is_active):
    """1.0 if the machine already has jobs running on it (placing here avoids
    activating a new machine and adds nothing to the active-machine-usage term),
    else 0.0. Pass the flag explicitly from your observation's running-jobs data;
    do not infer it from free vs capacity alone (a machine can be "active" with
    zero jobs during a drain/cooldown window, depending on task semantics).
    """
    return 1.0 if machine_is_active else 0.0


def score_placement(machine, job, typical_job_shape, weights, machine_is_active=False):
    """Weighted marginal cost of placing `job` on `machine`. Lower = better.
    `weights` is the config-driven dict, e.g. {"fragmentation": 1.0, "consolidation": 0.5}.
    Only combines the *placement-local* terms (fragmentation, consolidation);
    rejection/waiting/lateness terms are decided at the start/defer/reject level,
    not per-candidate-machine.
    """
    after = apply_allocation(machine, job)
    frag = fragmentation_score(after["free"], typical_job_shape)
    cons = consolidation_bonus(machine_is_active)
    return weights.get("fragmentation", 1.0) * frag - weights.get("consolidation", 0.0) * cons


def best_machine(job, machines, typical_job_shape, weights, active_machine_ids=()):
    """Convenience: find the feasible machine minimizing score_placement.
    Returns machine_id or None if no machine is feasible.
    """
    candidates = find_feasible_machines(job, machines)
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda mid: score_placement(
            machines[mid], job, typical_job_shape, weights,
            machine_is_active=mid in active_machine_ids,
        ),
    )
