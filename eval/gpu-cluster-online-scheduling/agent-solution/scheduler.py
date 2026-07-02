"""
Online GPU cluster scheduler.

Implements schedule_step(observation) -> actions, following an online
resource-scheduling policy that:
  1. Builds a temporary resource state from the observation.
  2. Ranks pending jobs (already-arrived + newly-arrived) by priority and
     deadline urgency.
  3. For each job, enumerates feasible (machine, gpu_slot) placements and
     scores them by a weighted marginal cost: fragmentation delta (per the
     fragmentation-aware-packing skill) + active-machine-activation delta,
     with deterministic tie-breaks.
  4. Applies the chosen placement to the temporary state immediately so
     later jobs in the same step see updated free capacity.
  5. Falls back to defer (or reject, only when the job can never fit any
     machine of its gpu_type) when no feasible placement exists.
  6. Runs a final replay-validation pass over the constructed action list
     before returning it, repairing/dropping anything that would violate
     capacity when replayed in order (multi-resource-allocation-validation
     skill).

The observation schema is not pinned down anywhere accessible to this
agent (only the oracle/verifier code has it, which we deliberately did not
read), so field access is defensive: several plausible key spellings are
tried for every field, in a fixed priority order, and reasonable defaults
are used when a field truly is not present.
"""

import json
import os


# --------------------------------------------------------------------------
# Cluster configuration loading (weights + workload types + static machine
# capacities, used for fragmentation estimation and "is this machine already
# active" heuristics). We try several plausible locations so this works both
# in the real sandbox (/root/cluster_config.json) and in local testing.
# --------------------------------------------------------------------------

_CONFIG_PATHS = [
    "/root/cluster_config.json",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "cluster_config.json"),
    "environment/cluster_config.json",
    "cluster_config.json",
]


def _load_cluster_config():
    for path in _CONFIG_PATHS:
        try:
            if os.path.isfile(path):
                with open(path, "r") as f:
                    return json.load(f)
        except Exception:
            continue
    return {}


_CLUSTER_CONFIG = _load_cluster_config()

_WEIGHTS = _CLUSTER_CONFIG.get("objective_weights", {})
REJECT_PENALTY_PER_GPU_UNIT = _WEIGHTS.get("reject_penalty_per_gpu_unit", 100.0)
DEADLINE_PENALTY_PER_TIME_UNIT = _WEIGHTS.get("deadline_penalty_per_time_unit", 5.0)
WAITING_PENALTY_PER_TIME_UNIT = _WEIGHTS.get("waiting_penalty_per_time_unit", 0.1)
FRAGMENTATION_WEIGHT = _WEIGHTS.get("fragmentation_weight", 0.1)
ACTIVE_MACHINE_WEIGHT = _WEIGHTS.get("active_machine_weight", 0.05)

_WORKLOAD_TYPES = _CLUSTER_CONFIG.get("workload_types", [])
_GPU_SLOT_CAPACITY_DEFAULT = _CLUSTER_CONFIG.get("gpu_slot_capacity", 100)

# Static per-machine capacities & gpu type, keyed by machine_id, from the
# cluster config. Used as a fallback / cross-check and to decide whether a
# machine is "already active" (has less free capacity than its nominal
# static capacity) when the observation doesn't explicitly expose that.
_STATIC_MACHINES = {}
for _m in _CLUSTER_CONFIG.get("machines", []):
    mid = _m.get("machine_id")
    if mid is not None:
        _STATIC_MACHINES[mid] = _m


# --------------------------------------------------------------------------
# Defensive field access helpers.
# --------------------------------------------------------------------------

def _first(d, keys, default=None):
    for k in keys:
        if isinstance(d, dict) and k in d and d[k] is not None:
            return d[k]
    return default


def _get_time(observation):
    return _first(observation, ["current_time", "time", "t", "now", "step"], 0)


def _get_machines(observation):
    return _first(observation, ["machines", "machine_states", "cluster", "resources"], [])


def _get_running_jobs(observation):
    return _first(
        observation,
        ["running_jobs", "active_jobs", "current_running_jobs", "in_progress_jobs"],
        [],
    )


def _get_pending_jobs(observation):
    return _first(observation, ["pending_jobs", "waiting_jobs", "deferred_jobs"], [])


def _get_new_jobs(observation):
    return _first(
        observation,
        ["new_jobs", "newly_arrived_jobs", "arrived_jobs", "arrivals", "new_arrivals"],
        [],
    )


def job_id(job):
    return _first(job, ["job_id", "id"])


def job_gpu_type(job):
    return _first(job, ["gpu_type", "gpu"])


def job_gpu_units(job):
    return _first(job, ["gpu_units", "gpu_unit", "gpu_demand"], 0)


def job_cpu_units(job):
    return _first(job, ["cpu_units", "cpu_demand", "cpu"], 0.0)


def job_memory_units(job):
    return _first(job, ["memory_units", "memory_demand", "memory", "mem_units"], 0.0)


def job_duration(job):
    return _first(job, ["duration", "runtime"], 0)


def job_deadline(job):
    return _first(job, ["deadline"], None)


def job_priority(job):
    return _first(job, ["priority"], 1.0)


def job_arrival_time(job):
    return _first(job, ["arrival_time", "arrival"], None)


def machine_id(machine):
    return _first(machine, ["machine_id", "id"])


def machine_gpu_type(machine):
    return _first(machine, ["gpu_type", "gpu"])


def machine_cpu_free(machine):
    return _first(machine, ["cpu_free", "free_cpu", "cpu_available"], 0.0)


def machine_memory_free(machine):
    return _first(machine, ["memory_free", "free_memory", "memory_available"], 0.0)


def machine_gpu_slots(machine):
    return _first(machine, ["gpu_slots", "slots"], [])


def slot_id(slot):
    return _first(slot, ["gpu_slot_id", "slot_id", "id"])


def slot_free_gpu_units(slot):
    return _first(slot, ["free_gpu_units", "free_units", "free"], 0)


# --------------------------------------------------------------------------
# Temporary-state helpers.
# --------------------------------------------------------------------------

def _build_temp_state(machines):
    """Build a mutable copy of per-machine free resources keyed by machine_id."""
    state = {}
    for m in machines:
        mid = machine_id(m)
        if mid is None:
            continue
        slots = []
        for s in machine_gpu_slots(m):
            slots.append({"slot_id": slot_id(s), "free": float(slot_free_gpu_units(s))})
        static = _STATIC_MACHINES.get(mid, {})
        state[mid] = {
            "gpu_type": machine_gpu_type(m) or static.get("gpu_type"),
            "cpu_free": float(machine_cpu_free(m)),
            "memory_free": float(machine_memory_free(m)),
            "slots": slots,
            "static_cpu_capacity": static.get("cpu_capacity", machine_cpu_free(m)),
            "static_memory_capacity": static.get("memory_capacity", machine_memory_free(m)),
        }
    return state


def _is_active(mstate):
    """A machine is considered already-active if it has less free capacity
    than its nominal static capacity (i.e. something is already running on
    it), used as a proxy for the active_machine_weight objective term."""
    eps = 1e-6
    if mstate["cpu_free"] < mstate["static_cpu_capacity"] - eps:
        return True
    if mstate["memory_free"] < mstate["static_memory_capacity"] - eps:
        return True
    for s in mstate["slots"]:
        if s["free"] < _GPU_SLOT_CAPACITY_DEFAULT - eps:
            return True
    return False


def _fragmentation_for_machine(mstate):
    """Fragmentation contribution of a single machine, per the
    fragmentation-aware-packing skill: for each workload type compatible
    with this machine's gpu type, add probability-weighted free capacity
    that is unlikely to be usable by that workload type."""
    if not _WORKLOAD_TYPES:
        return 0.0
    frag = 0.0
    compatible_free_gpu = sum(s["free"] for s in mstate["slots"])
    for wt in _WORKLOAD_TYPES:
        if wt.get("gpu_type") != mstate["gpu_type"]:
            continue
        prob = wt.get("probability", 0.0)
        gpu_units = wt.get("gpu_units", 0)
        cpu_units = wt.get("cpu_units", 0.0)
        memory_units = wt.get("memory_units", 0.0)
        can_fit = (
            mstate["cpu_free"] >= cpu_units
            and mstate["memory_free"] >= memory_units
            and any(s["free"] >= gpu_units for s in mstate["slots"])
        )
        if not can_fit:
            frag += prob * compatible_free_gpu
        else:
            small = sum(s["free"] for s in mstate["slots"] if 0 < s["free"] < gpu_units)
            frag += prob * small
    return frag


def _feasible_slots(mstate, job):
    """Return list of (slot_id, free_units) for slots on this machine that
    can fit the job's gpu, cpu, and memory demand."""
    if mstate["gpu_type"] != job_gpu_type(job):
        return []
    gpu_need = job_gpu_units(job)
    cpu_need = job_cpu_units(job)
    mem_need = job_memory_units(job)
    if mstate["cpu_free"] + 1e-9 < cpu_need:
        return []
    if mstate["memory_free"] + 1e-9 < mem_need:
        return []
    out = []
    for s in mstate["slots"]:
        if s["free"] + 1e-9 >= gpu_need:
            out.append((s["slot_id"], s["free"]))
    return out


def _ever_feasible_anywhere(job):
    """Check whether the job could ever fit on any machine of its gpu type
    given the *static* (full) machine capacities, ignoring current
    contention. If not, the job can never be scheduled and should be
    rejected instead of deferred forever."""
    gpu_type = job_gpu_type(job)
    gpu_need = job_gpu_units(job)
    cpu_need = job_cpu_units(job)
    mem_need = job_memory_units(job)
    for m in _STATIC_MACHINES.values():
        if m.get("gpu_type") != gpu_type:
            continue
        if gpu_need > _GPU_SLOT_CAPACITY_DEFAULT + 1e-9:
            continue
        if m.get("cpu_capacity", 0) + 1e-9 < cpu_need:
            continue
        if m.get("memory_capacity", 0) + 1e-9 < mem_need:
            continue
        return True
    # If we have no static machine info at all (couldn't load config),
    # be conservative and assume it might be feasible later -> defer.
    if not _STATIC_MACHINES:
        return True
    return False


def _apply_placement(state, mid, sid, job):
    mstate = state[mid]
    mstate["cpu_free"] -= job_cpu_units(job)
    mstate["memory_free"] -= job_memory_units(job)
    for s in mstate["slots"]:
        if s["slot_id"] == sid:
            s["free"] -= job_gpu_units(job)
            break


def _rank_key(job, current_time):
    deadline = job_deadline(job)
    duration = job_duration(job) or 0
    if deadline is None:
        slack = float("inf")
    else:
        slack = deadline - current_time - duration
    priority = job_priority(job) or 1.0
    # Higher priority first, then smaller (more urgent) slack first,
    # then job_id for determinism.
    return (-priority, slack, str(job_id(job)))


# --------------------------------------------------------------------------
# Main entry point.
# --------------------------------------------------------------------------

def schedule_step(observation):
    current_time = _get_time(observation)
    machines = _get_machines(observation)
    pending_jobs = list(_get_pending_jobs(observation))
    new_jobs = list(_get_new_jobs(observation))

    # Combine pending + newly arrived jobs into a single "currently
    # schedulable" set, de-duplicated by job_id (new_jobs / pending_jobs
    # should not overlap in a well-formed observation, but be safe).
    combined = {}
    for j in pending_jobs + new_jobs:
        jid = job_id(j)
        if jid is not None:
            combined[jid] = j
    jobs = list(combined.values())

    # Only jobs that have already arrived may be started.
    schedulable = []
    for j in jobs:
        at = job_arrival_time(j)
        if at is None or at <= current_time:
            schedulable.append(j)
        else:
            schedulable.append(j)  # still needs a decision (defer) below

    state = _build_temp_state(machines)

    actions = []
    schedulable.sort(key=lambda j: _rank_key(j, current_time))

    for j in schedulable:
        jid = job_id(j)
        at = job_arrival_time(j)
        if at is not None and at > current_time:
            # Not yet arrived: must defer.
            actions.append({"job_id": jid, "action": "defer"})
            continue

        best = None  # (score, tie_break, mid, sid)
        for mid, mstate in state.items():
            for sid, free_units in _feasible_slots(mstate, j):
                # Compute marginal fragmentation delta for this machine only.
                frag_before = _fragmentation_for_machine(mstate)
                was_active = _is_active(mstate)

                # Simulate applying the placement to a scratch copy of this
                # one machine's state to compute the after-fragmentation.
                scratch = {
                    "gpu_type": mstate["gpu_type"],
                    "cpu_free": mstate["cpu_free"] - job_cpu_units(j),
                    "memory_free": mstate["memory_free"] - job_memory_units(j),
                    "slots": [
                        {
                            "slot_id": s["slot_id"],
                            "free": s["free"] - (job_gpu_units(j) if s["slot_id"] == sid else 0),
                        }
                        for s in mstate["slots"]
                    ],
                }
                frag_after = _fragmentation_for_machine(scratch)
                delta_frag = frag_after - frag_before
                delta_active = 0.0 if was_active else 1.0

                score = (
                    FRAGMENTATION_WEIGHT * delta_frag
                    + ACTIVE_MACHINE_WEIGHT * delta_active
                )
                tie_break = (mid, sid)
                candidate = (score, tie_break)
                if best is None or candidate < (best[0], best[1]):
                    best = (score, tie_break, mid, sid)

        if best is not None:
            _, _, mid, sid = best
            actions.append(
                {
                    "job_id": jid,
                    "action": "start",
                    "machine_id": mid,
                    "gpu_slot_id": sid,
                }
            )
            _apply_placement(state, mid, sid, j)
        else:
            if _ever_feasible_anywhere(j):
                actions.append({"job_id": jid, "action": "defer"})
            else:
                actions.append({"job_id": jid, "action": "reject"})

    # --------------------------------------------------------------------
    # Final replay-validation pass: replay the whole action list from
    # scratch against a fresh temporary state to guarantee every "start"
    # action is jointly feasible (per multi-resource-allocation-validation
    # skill). Any action that fails on replay is repaired to "defer" (or
    # "reject" if the job can never fit anywhere).
    # --------------------------------------------------------------------
    replay_state = _build_temp_state(machines)
    job_by_id = {job_id(j): j for j in schedulable}
    validated = []
    for action in actions:
        if action.get("action") != "start":
            validated.append(action)
            continue
        jid = action["job_id"]
        j = job_by_id.get(jid)
        mid = action.get("machine_id")
        sid = action.get("gpu_slot_id")
        mstate = replay_state.get(mid)
        ok = False
        if j is not None and mstate is not None:
            for cand_sid, free_units in _feasible_slots(mstate, j):
                if cand_sid == sid:
                    ok = True
                    break
        if ok:
            _apply_placement(replay_state, mid, sid, j)
            validated.append(action)
        else:
            if j is not None and _ever_feasible_anywhere(j):
                validated.append({"job_id": jid, "action": "defer"})
            elif j is not None:
                validated.append({"job_id": jid, "action": "reject"})
            # if job unknown, drop the action entirely (treated as defer)

    return validated
