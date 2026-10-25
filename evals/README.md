# Agent evals

About ten tickets for the canary, from trivial to awkward. Each run goes from the
`agent` label to production without help, and its numbers go into `results.csv`, one
row per run. Rerun the set after any change to `spec.md` or the AGENTS.md template,
one change at a time, and compare with the previous run.

To run a ticket: create an issue in the canary with the ticket's title and body, label
it `agent`, and record from the runs:

- `reached_production`: yes if the change was merged and the deploy's verify passed;
- `minutes_label_to_production`: from the label to a green deploy;
- `api_cost_usd` and `turns`: from the agent and review runs' logs;
- `review_rounds`, `human_interventions` and `defects_after_merge`;
- `gantry_sha`: the gantry commit the canary's workflows use.

Tickets 09 and 10 are deliberately awkward: several models, migrations, and a
permission rule the reviewer should check.

## Notes on the runs

- **01-note-count (2026-10-25), the first end-to-end run.** The agent run itself took 3m21s and 23 turns; Claude reported $0.20 at API rates (not billed: the run uses a subscription token). Label to production took about 25 minutes, but that includes five pipeline fixes made by hand while it ran (the `human_interventions` column): the push on a revoked token, the push check using `git fetch`, a mypy failure from the missing `settings_local.py` on a clean checkout, a stale merge preview, and two review-workflow bugs. None were the agent's mistakes. The AI review approved in round 1 with a minor finding the agent had left in ("1 notes" in the singular), counted as one defect after merge.
