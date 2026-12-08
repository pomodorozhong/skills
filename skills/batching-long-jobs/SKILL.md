---
name: batching-long-jobs
description: Plan long jobs (model runs, benchmarks, builds, data processing) to run while the user is away from the computer, and write them as one disposable, resumable run folder that reports how long each step took. Use when the user will be away, on a break, or asleep for a while and wants jobs run meanwhile, asks to chain long runs back to back, or asks for an overnight or disposable run script. Not for scripts that belong in a project, or for jobs on a recurring schedule or at a set time.
---

# Batch long jobs

Turn a list of long jobs and a time window into one run folder the user can start before leaving, stop at any time, and resume. When the user is back, the run's report says what ran, how long each step took and where each output is.

The run folder is disposable and lives outside every Git repository. It never commits, pushes, switches branches or edits a project's code or settings: it only runs jobs and writes their outputs.

## 1. Collect the jobs

Take the jobs from the user, or from the skill that called this one. For each job, find:

- **Command:** what to run, and in which folder.
- **Output folder:** where it writes. A job that adds to a project's existing output folder writes there; anything else gets `out/<step>/` in the run folder.
- **Kind:** `whole` if stopping it loses all its work, `checkpoints` if a rerun continues where it stopped, and how often it saves (for example "after each of 19 inputs, about every 6 minutes"). A job that skips finished work on a rerun is `checkpoints`.
- **Readiness:** a quick check that changes nothing (the checkout is on the right branch, the environment exists, an input is there), and any job it must follow.
- **Estimate:** minutes, from [estimating](references/estimating.md).
- **What it competes for:** GPU, memory, a checkout. Steps run one at a time, so two jobs that compete never overlap.

Ask about anything you can't find. Don't guess a command.

## 2. Fit the window and get approval

- Order the jobs: `whole` steps first, by priority; `checkpoints` steps last, the most often saved at the very end. If the user is back early, or the estimates are off, stopping then loses only the progress since a checkpoint.
- Keep about 15% of the window free. A `whole` step that doesn't fit stays out; the last `checkpoints` step may run past the end of the window. Nothing stops the run when the window ends: the user stops it when they're back, or lets it finish.
- Show the plan before writing anything: a table of the steps in order, with kind, estimate and expected end time; what stopping during each step would lose; and the jobs left out, with the reason. Wait for the user's approval or edits.

For example, for a 3-hour window starting at 13:20:

| # | Step | Kind | Estimate | Ends | Stopping during it loses |
| --- | --- | --- | --- | --- | --- |
| 1 | Train the small model | whole | 45 min | 14:05 | all of it |
| 2 | Score every input | checkpoints, about every 6 min | 90 min | 15:35 | up to 6 min |

Left out: the full benchmark (about 4 hours, doesn't fit the window).

## 3. Write the run folder

1. Create `<runs folder>/<YYYY-MM-DD-HHMM>-<slug>/`, outside every Git repository. Use the folder the user or the calling skill names; otherwise `~/runs/`.
2. Copy [assets/run.sh](assets/run.sh) and [assets/README.md](assets/README.md) into it, keep `run.sh` executable, and replace the template's example steps with one `ready` line per check and one `step` line per job:

   ```bash
   ready "Score every input" test -d ~/data/inputs
   step "Score every input" ~/project-runs/scores 90 checkpoints ~/project/.venv/bin/python ~/project/score.py --out "$STEP_OUT"
   ```

   A command sees its output folder as `STEP_OUT` and the run folder as `RUN_DIR`. Use absolute paths, because steps run from the run folder. `ready "B" ok "A"` makes B wait for A to finish. When a check tests something an earlier step creates, moves or deletes, say so with `after`: `ready "B" after "A" test -d ~/out/a`. A dry run can't test such a check before A has run, so it reports it as checked later instead of testing it against the state before the run. Read every `ready` line and ask whether an earlier step changes what it tests.
3. Fill in the README: why each step runs, the table from the plan, what the run needs, and where things are.
4. If a job writes a time or memory report of its own, keep one per attempt and combine them; see [pitfalls](references/pitfalls.md).

## 4. Check it

- `bash -n run.sh`, then `./run.sh --dry-run`. It exits 1 if a check it can test fails, but it can't test a check marked `after` (or `ok`) an earlier step that would run, so an exit of 0 says nothing about those. It prints the lines and the report a run would print: check the order, output folders and expected times against the plan, and that each check it reports as "checked only at its turn" will pass after the step it waits for.
- Test any logic of your own (combining reports, parsing output) on made-up input in a scratch folder, not on the real outputs.
- Never start a long run to test it.

## 5. Hand it over

Give the run folder's path and the start command in their own code blocks:

```bash
<run folder>/run.sh
```

Start it yourself only if the user asked you to, and then in the background. Say when it should end, that it keeps going until every step is done, that Ctrl-C stops it and running it again resumes it, and that `./run.sh --progress` shows which steps are done, which one is running with its last output and what stopping it now would lose, and the expected end.

Then write the run folder's path where the user or the calling skill keeps notes for later (a handoff note, an issue, a task), so whoever does step 6, maybe in another session, can find it.

## 6. When the user is back

Run `./run.sh --progress` (or read `report.txt`) and each step's output. Look first for skipped steps: one marked `skipped (ready at start, not now)`, listed under "CHECK run.sh" at the top of the report, was skipped by a likely mistake in `run.sh`, so fix its check and give `./run.sh` again to run it. Report each step's outcome and time against its estimate, and for a step that stopped, what is left and how long it needs. To resume it, give `./run.sh` again. Write the results where the user or the calling skill keeps them, and fill in the README's Results section.
