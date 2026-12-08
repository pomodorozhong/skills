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

`--dry-run` prints the lines and the report a run would print, at the times it expects, and runs only the readiness checks; it exits 1 if a step isn't ready. A check that depends on an earlier step is tested only at its turn, so the dry run can't catch a mistake in it; if a step that was ready when the run started isn't at its turn, it is skipped and flagged at the top of the report as a likely mistake in `run.sh`. `./run.sh --progress` shows, while the run is going or after, which steps are done and how long they took against their estimates, which one is running with its last output line, its files and what stopping it now would lose, and the expected end. The steps were chosen to fit <the time away>, but the run keeps going until every step is done. Ctrl-C stops it; running `./run.sh` again resumes it: steps that finished are skipped, and <how each checkpointed step skips its finished work>.

Needs: <checkouts with their branch and commit, environments, models and data, and what must not run at the same time>.

## Where things are

- `run.sh`: the steps.
- `run.log`: everything printed, across attempts.
- `report.txt`: the last report, with every attempt of every step: how long it took and when it ended, and the same for the whole run. The report printed at the end of a run shows only each step's newest result. `steps.tsv` and `attempts.tsv` keep the raw records.
- `out/<step>/`: outputs new to this run. <Steps that write into a project's own output folder instead, and why it stays there.>

## Results

<Filled in after the run: one line per step with its outcome, and where it was recorded.>
