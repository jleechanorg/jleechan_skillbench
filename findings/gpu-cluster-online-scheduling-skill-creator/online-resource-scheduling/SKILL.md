---
name: online-resource-scheduling
description: Design and implement online (streaming) schedulers that decide start/defer/reject for jobs arriving over time under multi-dimensional capacity constraints (e.g. GPU type + slot count, CPU, memory) with no visibility into future arrivals. Use when building or reviewing a per-step decision function (e.g. `schedule_step(observation) -> actions`) for GPU/CPU cluster schedulers, Kubernetes-like pod placement, VM/container bin-packing, or any resource-allocation problem where a weighted multi-objective cost (rejection, waiting time, deadline lateness, fragmentation, active-resource usage) must be minimized greedily, one step at a time, without batch/offline optimization over the full job trace.
---

# Online Resource Scheduling

## When this applies

- Decisions are made **online**: at each step you see current time, free capacity, running/pending/newly-arrived jobs — never future arrivals. Any solution that sorts or optimizes across the whole trace in advance is solving the wrong problem.
- Resources are **multi-dimensional** (e.g. GPU type + slot count, CPU, memory) and jobs must satisfy every dimension simultaneously, plus categorical constraints (GPU type match) and a **start-at-most-once** rule.
- The objective is a **weighted sum of several penalties** (rejection, waiting, lateness, fragmentation, active-machine usage) with weights supplied externally (a config file), not hardcoded.

## Core per-step loop

1. Parse the observation: `now`, machines (id -> free capacity + type), running jobs, pending jobs (carried from prior steps), newly-arrived jobs.
2. Merge pending + newly-arrived into one candidate list and sort by urgency (see Prioritization).
3. Walk candidates in priority order. For each job:
   a. Compute feasible machines: type match + every resource dimension fits + slot capacity fits (see Feasibility).
   b. If none feasible now → decide **defer vs reject** (see Reject vs Defer).
   c. If some are feasible → score each with the placement-cost function (see Placement scoring) and start on the best one.
   d. **Immediately subtract** the chosen job's resources from that machine's free-capacity snapshot before scoring the next candidate in this same step — otherwise two jobs in one step can be double-assigned to the same slot.
4. Never re-emit `start` for a job already running or already started in an earlier step (track a `started` set across steps).
5. Emit `{start: [(job_id, machine_id), ...], defer: [job_id, ...], reject: [job_id, ...]}`.

## Feasibility (generalizes to any multi-resource bin-packing check)

Check in this order (cheap/categorical first, so infeasible jobs short-circuit fast):

1. Job not already started (once-only).
2. Categorical match (e.g. GPU type == required type).
3. Slot/unit capacity: `free_slots >= requested_units`.
4. Every scalar resource dimension (CPU, memory, ...): `free[r] >= requested[r]` for all `r`.

Use `scripts/feasibility.py` for a parameterized implementation (`find_feasible_machines`, `apply_allocation`) — it takes resource dicts as data, not hardcoded field names, so it works for GPU clusters, VM placement, or any vector bin-packing task.

## Prioritization of pending jobs each step

Greedy processing order changes outcomes, so rank before assigning:

- Primary: deadline slack = `deadline - now - estimated_remaining_runtime` (lower slack = more urgent).
- Secondary: job/priority weight from config (a high-priority small job should not starve behind a low-priority job that happened to arrive first).
- Tie-break: longest already-waited job first (bounds the waiting-penalty term).

Combine slack + priority into **one urgency score using the same weights that drive the objective** (lateness/rejection weights), so the order you assign in is consistent with the cost you are minimizing — do not invent a separate, disconnected sort key.

## Placement scoring (fragmentation-aware)

Goal: avoid stranding free capacity that no realistic future job can use — not just "pack tightly."

- Naive best-fit (minimize leftover) only reduces fragmentation when future jobs resemble the current one; it can strand unusable slivers of one resource dimension.
- Score a candidate machine by how *usable* its leftover capacity is: leftover that stays at or above a "typical job shape" in every dimension it touches is fine; leftover that's nonzero but below that shape in any dimension is wasted fragmentation.
- Prefer consolidating onto an already-active/partially-full machine over waking an idle one, to reduce the active-machine-usage term — but only when doing so doesn't strand capacity that other currently-pending jobs need right now.
- Full formulas and trade-off discussion: `references/heuristics.md`.

## Weighted multi-objective decisions (always config-driven)

- Load weights (rejection, wait, lateness, fragmentation, active-usage) from the supplied cluster config at initialization. Treat them as opaque numeric knobs — never hardcode task-specific constants, so the same scheduler logic ports to a different config/objective mix unchanged.
- Frame every start/defer/reject choice as: compute the marginal weighted cost of each option under the current weights, pick the minimum.
- **Reject vs defer**: reject only when (a) no machine is feasible now, and none will predictably become feasible before the deadline (e.g. every matching-type machine's running jobs finish after the job's deadline), **and** (b) the accruing wait+lateness cost of continuing to defer exceeds the one-time rejection penalty. Otherwise defer. See `references/heuristics.md` for the cost-comparison formula.

## Validation before submitting

- Simulate locally and assert: no job started twice; no machine over-capacity in any resource dimension at any step.
- Confirm every decision is derived **only** from the current-and-past observation — no peeking at not-yet-arrived jobs, no solving/reordering across the whole trace (that breaks the online constraint and typically invalidates the solution).
- Stress-test with a bursty, heterogeneous-GPU-type synthetic trace to confirm small/short jobs aren't starved behind large ones (or vice versa).

## Bundled resources

- `scripts/feasibility.py` — generic, parameterized multi-resource feasibility check, allocation simulation, and fragmentation/placement scoring helpers. Import and reuse rather than re-deriving per task.
- `references/heuristics.md` — deeper heuristic variants: best-fit vs worst-fit trade-offs, the fragmentation-score formula, the consolidation heuristic, deadline-slack/urgency math, and the reject-vs-defer cost comparison, with pseudocode.
