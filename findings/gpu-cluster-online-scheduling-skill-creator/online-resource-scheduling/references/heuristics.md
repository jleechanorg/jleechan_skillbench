# Online Scheduling Heuristics — Reference

## Table of contents
1. Best-fit vs worst-fit
2. Fragmentation-score formula
3. Consolidation heuristic
4. Deadline slack / urgency scoring
5. Reject-vs-defer cost comparison
6. Why myopic greedy scoring is correct here (not a shortcut)

## 1. Best-fit vs worst-fit

- **Best-fit** (place on the machine with the least leftover capacity after the job fits) minimizes leftover per placement, but if future jobs are shaped differently from the current one, it strands many small unusable slivers across many machines — worse fragmentation over time.
- **Worst-fit** (place on the machine with the most leftover) spreads load and keeps leftover chunks large enough to be reusable, at the cost of activating more machines sooner (raising the active-machine-usage term).
- Neither is universally correct. Use the fragmentation-usability score (below) instead of raw leftover size — it captures the actual failure mode ("can a plausible future job use what's left?") rather than a leftover-size proxy.

## 2. Fragmentation-score formula

Given a machine's free-capacity vector *after* a candidate placement, and a "typical job shape" vector `T` (the expected/median resource request across the current pending-job distribution — recompute this each step from the live pending queue, don't hardcode it):

```
frag_score(free_after, T) = sum over resource dims d of:
    max(0, T[d] - free_after[d])   if free_after[d] > 0 and T[d] > 0
    0                                otherwise
```

This is 0 when the leftover in every touched dimension is either exactly 0 (fully consumed, nothing stranded) or still >= the typical job's need (still usable). It is positive when leftover is a nonzero sliver too small for a typical future job — the wasted-fragmentation case.

`typical_job_shape` should be derived live, e.g. the per-dimension median or mean of `resources` across currently pending jobs (or a short trailing window of recent arrivals). Recompute it each step; a static constant will not track workload-mix drift.

## 3. Consolidation heuristic

Placing a job on a machine that already has running jobs (vs. activating an idle machine) avoids incurring the active-machine-usage penalty again. Give consolidation a bonus in the placement score:

```
score = weights.fragmentation * frag_score(...) - weights.consolidation * is_already_active
```

Caveat: don't consolidate so aggressively that you strand capacity a different, currently-pending job needs *this step* — check feasibility for all pending jobs' likely near-term needs before committing to a tight pack, or at minimum re-evaluate consolidation choices against the full pending queue, not just the job currently being placed.

## 4. Deadline slack / urgency scoring

For a job with `deadline`, `now`, and `estimated_remaining_runtime` (use the job's requested runtime if no better estimate exists):

```
slack = deadline - now - estimated_remaining_runtime
```

- `slack <= 0`: starting now (or later) will already be late — either this job is already accruing lateness penalty, or it needs to be reconsidered for rejection if lateness cost has grown past the rejection penalty.
- Rank pending jobs by ascending slack, then by descending priority weight, then by descending time-already-waited. Recompute every step — slack shrinks as time passes even for jobs that don't change otherwise.

## 5. Reject-vs-defer cost comparison

At each step, for a job with no feasible machine right now, compare:

- **Cost of deferring one more step**: `wait_weight * 1 (unit of wait time)` + any newly-accrued `lateness_weight` portion if the job is already past or will now certainly miss its deadline.
- **Cost of rejecting now**: `rejection_weight * priority_weighted_gpu_units` (a one-time cost, per the objective's rejection term).

Defer while continuing-cost-so-far-and-projected < one-time rejection cost, AND there is a plausible future machine (e.g. a running job of the required GPU type will free up before the deadline). Reject once either condition fails: the deadline is unreachable even in the best case, or the accumulating wait/lateness cost has exceeded what rejecting now would have cost — waiting further only makes the eventual choice worse.

## 6. Why myopic greedy scoring is correct here (not a shortcut)

This is an **online** problem: no visibility into future arrivals means there is no valid way to compute a globally optimal assignment at decision time — any offline/batch solve either cheats (uses future data) or is solving a different, offline version of the problem. The right target is a *greedy heuristic that minimizes marginal weighted cost at each decision*, using the best available proxies for future risk (typical job shape for fragmentation, deadline slack for urgency, consolidation for machine-usage). This is not an approximation to an optimal batch solution — it *is* the online problem's intended solution class. Don't try to look ahead into not-yet-arrived jobs or replan across the whole trace; that breaks the problem's online constraint even if it produces a lower score in a specific test trace.
