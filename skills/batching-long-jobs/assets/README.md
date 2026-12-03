# <YYYY-MM-DD-HHMM>-<slug>

<One sentence: what this run produces or answers.>

## Why

<What waits on each result: the decision, issue, PR or task, with links. This folder is disposable: once the results are recorded there, it can be deleted.>

## Steps

In run order: steps that lose all their work when stopped come first, steps that resume where they stopped come last.

| Step | What it does | Kind | Estimate | Based on | Writes to |
| --- | --- | --- | --- | --- | --- |
| <name as in run.sh> | <one line> | whole | <45 min> | <an earlier run's steps.tsv, or a guess> | `out/<step>/` |
| <name> | <one line> | checkpoints, every <5 min> | <90 min> | <…> | <a project's output folder> |

Left out, and why: <jobs considered but not in this run: not ready, too long for the window, or need an approval>.

## How to run

```bash
./run.sh --dry-run
./run.sh
```

`--dry-run` prints what a run would, with each step's command in place of its output and the times it expects, but runs only the readiness checks; it exits 1 if a step isn't ready. `./run.sh --progress` shows, while the run is going or after, which steps are done, which one is running and the expected end. The steps were chosen to fit <the time away>, but the run keeps going until every step is done. Ctrl-C stops it; running `./run.sh` again resumes it: steps that finished are skipped, and <how each checkpointed step skips its finished work>.

Needs: <checkouts with their branch and commit, environments, models and data, and what must not run at the same time>.

## Where things are

- `run.sh`: the steps.
- `run.log`: everything printed, across attempts.
- `report.txt`: the last report, with how long each step took and when it ended, and the same for the whole run. `steps.tsv` and `attempts.tsv` keep every attempt.
- `out/<step>/`: outputs new to this run. <Steps that write into a project's own output folder instead, and why it stays there.>

## Results

<Filled in after the run: one line per step with its outcome, and where it was recorded.>
