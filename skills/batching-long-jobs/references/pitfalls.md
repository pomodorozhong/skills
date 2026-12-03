# Pitfalls

Mistakes that make a batch of long jobs lose work or report it wrong.

- **A resumed run reports only its last part.** A job's own time or memory report (`/usr/bin/time -o FILE`, a profiler's output) is overwritten by each attempt. Write one per attempt (`FILE.1`, `FILE.2`, …) and combine them when the step finishes: add the times, keep the highest memory peak. The template's own report already covers every attempt.
- **A partial output looks finished.** A job stopped mid-write leaves a file that a rerun takes as done. Mark an item finished only by writing its marker last (a `run.json`, a `.done` file), or write to a temporary name and rename it when complete.
- **A job that skips finished work still needs a marker per item.** A job that redoes everything on a rerun is `whole`, however long it is, and goes before the checkpointed ones.
- **The checkout moved under the run.** Another session switched the branch, or pulled, in the checkout a step runs from. Check the branch and commit in a `ready` line, and use a worktree of its own for a long job.
- **The machine slept.** The template keeps a Mac awake while it runs (`caffeinate`), but not a laptop with its lid closed on battery. Say so when the user will be away for long.
- **A step downloads instead of failing.** A missing model or package may start a long download that the estimate didn't include. Fetch everything before the run, and switch downloads off where the tool allows it (for example `HF_HUB_OFFLINE=1`).
- **Stopping didn't reach the job's children.** The template runs each step in its own process group and stops the whole group. A job that starts detached processes of its own (daemons, `nohup`) needs its own stop.
- **A step asks a question.** Nobody is there to answer, so the template gives each step no input: a prompt (a login, a y/N confirmation) reads end-of-input and usually fails at once instead of waiting all night. Pass the tool's non-interactive option (`--yes`, `-y`, a token in the environment) so it doesn't ask at all.
- **Two heavy jobs at once.** Steps run one at a time on purpose. Don't put `&` inside a step to run jobs side by side unless they don't compete for memory, GPU or disk.
