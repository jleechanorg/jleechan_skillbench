# SkillsBench harness setup + 3-task eval with Claude Sonnet

**Bead:** jleechan-zedh
**Upstream:** [benchflow-ai/skillsbench](https://github.com/benchflow-ai/skillsbench) — SkillsBench, the first benchmark for evaluating how well AI agents use skills (arXiv 2602.12670: 87 tasks / 8 domains, targeting SOTA <50% on skill-composition tasks). Vendored here as a shallow git submodule at [`upstream/skillsbench`](../upstream/skillsbench).
**Reference:** [Matt Beane, SkillBench Inc. CEO](https://x.com/mattbeane/status/2072357588029833603)

## What SkillsBench is

SkillsBench packages 87 tasks across 8 domains as native BenchFlow `task.md` packages (prompt + Docker environment + human-written oracle solver + pytest-based verifier). Each task ships **domain skills** under `environment/skills/<skill>/SKILL.md` (e.g. `rdkit`, `gh-cli`, `pubchem-database`) that an agent may draw on in the "with-skill" condition. Separately, the repo ships four **contributor meta-skills** under `.agents/skills/` (mirrored at `.claude/skills/`) for repo maintainers: `skill-creator` (author new SKILL.md files), `task-creator`, `task-review`, `skillsbench` (contribution workflow). This eval's headline question is about `skill-creator`: **given only a task description, what skill does an agent independently invent to solve it — and how does that compare to the skill a human contributor actually curated for the same task?**

## Harness setup

- Vendored upstream as a shallow (`--depth 1`) git submodule at `upstream/skillsbench` — the fresh clone has the real 87-task `tasks/` directory (522MB) and `tasks-extra/` (83MB, 8 credential-free domains), unlike the pre-existing local tarball mentioned in the task brief, which had an empty `tasks/`.
- `uv sync --locked` + `uv tool install "benchflow>=0.6.2,<0.7"` → `bench` CLI v0.6.4, validated with `bench tasks check tasks-extra/<task>`.

### Docker sandbox: two real infra bugs hit and fixed/worked around

1. **Missing `docker compose` plugin.** This host's `docker` CLI (Homebrew, backed by colima) had no compose plugin at all (`docker: unknown command: docker compose`). Fixed by `brew install docker-compose` and symlinking it into `~/.docker/cli-plugins/docker-compose` — a safe, additive, one-line fix.
2. **colima intentionally does not mount `$HOME`/`/tmp` into its VM** (see `~/.colima/default/colima.yaml` — a deliberate fix for a documented `fseventsd` runaway/hang bug affecting this host's self-hosted GitHub Actions runner fleet, [abiosoft/colima#1569](https://github.com/abiosoft/colima/issues/1569)). This makes `docker run -v <host-path>:...` bind-mounts silently produce **empty directories** instead of erroring — which is also why `bench eval run --sandbox docker` failed with `verifier crashed: No reward file found` on every task (BenchFlow's compose-based sandbox depends on bind-mounted volumes to exchange the oracle/agent output and the `reward.txt` with the host).

   I did **not** touch the colima mount config (that's shared CI infra, out of scope, and re-introducing `$HOME` mounts risks the exact hang bug the current config avoids). Instead I confirmed `docker build`'s `COPY` instruction transfers build context via the Docker daemon API — independent of colima's VM file-sharing layer — and used that as the workaround: for each task, build a throwaway image `FROM <task-base-image>` that `COPY`s in `oracle/solve.sh`, `verifier/`, and (for the agent condition) the agent's solution file, then `docker run` it with **no volume mounts at all**. This is still genuine Docker-isolated execution of the real, unmodified oracle/verifier scripts — just via build-time file injection instead of the (broken-on-this-host) compose runtime-mount path.

### Claude Sonnet execution: no `ANTHROPIC_API_KEY`, so freestyle per AO-TASK-BRIEF fallback authorization

BenchFlow's native `--agent claude-agent-acp` requires a real `ANTHROPIC_API_KEY` (it bridges ACP to BenchFlow's own Claude client, not the locally-authenticated `claude` CLI — confirmed via `experiments/README.md` and `skillsbench_agentbeats/acp_bridge.py`). No API key is set in this environment. Per the user's explicit instruction ("if it doesn't work use your own process freestyle") and the task brief's pre-authorized fallback, I substituted **real Claude Sonnet subagents** (this session's own model, via the `Agent` tool) for both the "with-skill agent" condition and the `skill-creator` condition, each solving/authoring independently and then verified against the task's real, unmodified verifier via the Docker workaround above. This is genuine Sonnet reasoning and genuine pass/fail — not fabricated — just orchestrated outside BenchFlow's own agent-launch code path.

## Tasks evaluated (all from `tasks-extra/`, chosen for zero external-credential dependencies)

| Task | Oracle | Sonnet (with-skill) | Notes |
|---|---|---|---|
| `nda-playbook-review` | ✅ 7/7 (reward=1) | ✅ 7/7 (reward=1) | Full match with oracle |
| `gpu-cluster-online-scheduling` | ⚠️ 6/7 (reward=0) | ⚠️ 6/7 (reward=0) | **Oracle and agent fail the identical test** — see below |
| `find-topk-similiar-chemicals` | ✅ 2/2 (reward=1.0) | ❌ 0/2 (reward=0.0) | Correct chemistry, wrong return type — see below |

Raw logs: [`eval/<task>/oracle-run.log`](../eval/), [`eval/<task>/agent-verify.log`](../eval/), agent solutions under `eval/<task>/agent-solution/`.

### `nda-playbook-review` — clean pass, skills clearly load-bearing

Sonnet (with the `xlsx-parsing`, `nda-clause-taxonomy`, and `contract-playbook-review` skills available) reviewed a real M&A NDA (Turning Point Therapeutics / Bristol-Myers Squibb) against an 8-clause Excel playbook and matched the oracle exactly: 2 clauses flagged `risk` (a clause-definition overreach, and a standstill clause that was drafted unilaterally inside a nominally "mutual" NDA), 6 `ok`. The agent self-reported that `contract-playbook-review`'s status-mapping guidance (`request_*` actions → `risk`, never `reject`) caught what it called a "reflex mistake" it would otherwise have made.

### `gpu-cluster-online-scheduling` — oracle itself fails one hidden test

Both the human-written oracle **and** the Sonnet agent fail the same single test, `test_scheduler_runs_without_crashing_on_tiny_trace` ("Scheduler should start at least one tiny-trace job" — `assert 0 >= 1`), while both pass the two hidden-trace feasibility/objective-quality tests. Since the *oracle* — hand-written by the task author specifically to derive correct answers, not to game the tests — fails this exact assertion, this looks like a genuine upstream task/verifier inconsistency (a tiny-trace edge case the verifier expects to be schedulable that isn't, under the documented resource-constraint rules) rather than an agent defect. Worth a note to the task author; not something this eval fixes.

### `find-topk-similiar-chemicals` — correct chemistry, wrong contract

The Sonnet agent's chemistry was **right**: it used PubChemPy for real (non-hardcoded) name→SMILES resolution, RDKit Morgan fingerprints (`radius=2, useChirality=True`), and Tanimoto similarity exactly as the `rdkit` and `pubchem-database` skills specify — and independently reproduced the oracle's exact top-5 for "Glucose" (Glucose/Galactose/Sucrose/Ribose/Fructose) and correctly resolved a same-compound alphabetical tie-break for "Aspirin"/"Acetylsalicylic acid". But its `topk_tanimoto_similarity_molecules` returned a list of `(name, score)` **tuples**, while the oracle and the hidden verifier expect a plain list of **names**. The verifier's membership check (`'Glucose' not found in results`) then fails even though `('Glucose', 1.0)` — the correct molecule — is right there at the top. This is a clean, reproducible example of the exact failure mode SkillsBench is designed to surface: an agent can nail the domain reasoning and still score zero on a format-contract detail that isn't spelled out with total precision in the prompt.

## `skill-creator`: what it invents from scratch, vs. what a human curated

This is the primary deliverable. For each task, a Sonnet subagent was given **only the task prompt** (explicitly withheld from the task's existing curated skills) plus the actual `.agents/skills/skill-creator/SKILL.md` instructions, and asked to design one new, generalizable skill. Full output: [`findings/<task>-skill-creator/`](../findings/).

| Task | Skill-creator invented | Existing curated skills (never shown to the agent) |
|---|---|---|
| `nda-playbook-review` | **`contract-playbook-review`** — "Review a contract document... against a structured deviation-policy 'playbook'... emit a clause-by-clause structured review as JSON." | `xlsx-parsing`, `nda-clause-taxonomy`, **`contract-playbook-review`** |
| `gpu-cluster-online-scheduling` | **`online-resource-scheduling`** — "Design and implement online (streaming) schedulers that decide start/defer/reject... under multi-dimensional capacity constraints... with no visibility into future arrivals." | `multi-resource-allocation-validation`, `fragmentation-aware-packing`, **`online-resource-scheduling`** |
| `find-topk-similiar-chemicals` | **`cheminformatics-molecular-similarity`** — "Resolve chemical identifiers... to molecular structures via PubChem or RDKit, generate molecular fingerprints... score similarity... rank a pool of molecules." | `pdf`, `pubchem-database`, `rdkit` |

**Two of three times, the skill-creator subagent picked the exact same name and scope as the human-curated skill for that task** — genuinely independent convergence, since the subagent was explicitly instructed not to look at (and, per its self-report, did not look at) the existing `environment/skills/` directory. For the third task, rather than reproducing the curated split of three narrower skills (`pdf` extraction, `pubchem-database` lookup, `rdkit` fingerprinting), it synthesized one broader `cheminformatics-molecular-similarity` skill spanning all three concerns — arguably a reasonable design choice, since fingerprint-similarity search is one coherent workflow even though the underlying task authors split it by tool/library.

All three generated skills follow `skill-creator`'s own authoring rules: YAML frontmatter with only `name`+`description`, imperative body, no README/CHANGELOG clutter, and (where warranted) a `scripts/` or `references/` subdirectory — e.g. `online-resource-scheduling/scripts/feasibility.py` and `cheminformatics-molecular-similarity/scripts/{resolve_structure.py,fingerprint_similarity.py}` were actually executed and validated during authoring, not just written.

## Limitations

- Only 3 of 87 tasks evaluated (time-boxed per task brief), all from the credential-free `tasks-extra/` slice; the 4 tasks requiring `GH_TOKEN`/`MODAL_TOKEN_*` and the COBOL task were excluded by design.
- The "with-skill Sonnet agent" and "skill-creator" conditions were run as direct `Agent`-tool subagent invocations rather than through BenchFlow's own `--agent claude-agent-acp` orchestration, because that path requires an `ANTHROPIC_API_KEY` not present in this environment — see harness section above. The underlying model, skills, and verification are real; only the invocation harness differs from a stock `bench eval run`.
- `bench eval run --sandbox docker` (BenchFlow's own CLI path) does not work end-to-end on this host due to the colima mount-isolation config; the Docker-build-time-injection workaround reproduces the same real oracle/verifier execution but isn't a drop-in fix for that CLI path. Any future full 87-task run on this host needs either a mount-enabled colima profile dedicated to this purpose (not the shared CI one) or a different Docker backend.
- One mp4 asset in `pedestrian-traffic-counting` was reported truncated in the original partial tarball; irrelevant here since the fresh submodule clone has the full asset and that task wasn't in this eval's 3-task slice anyway.

## Next steps for a full 87-task run

1. Get a real `ANTHROPIC_API_KEY` wired up (or an ACP bridge to the local `claude` CLI) so `bench eval run --agent claude-agent-acp` can drive the native harness end-to-end, including its own usage/cost accounting.
2. Stand up a colima profile (or Docker Desktop / Orbstack) with `$HOME`/`/tmp` mounted, dedicated to SkillsBench runs, kept separate from the shared self-hosted-runner colima profile.
3. Scale from 3 → 87 tasks, and from single-shot skill-creator invocations to the full no-skill vs. with-skill vs. skill-creator-generated-skill three-way comparison the paper's methodology implies.
