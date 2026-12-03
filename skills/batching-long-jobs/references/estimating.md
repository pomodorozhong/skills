# Estimating a step

Use the best source available, and say which one each estimate came from in the README's Steps table.

1. **An earlier run of the same job:** its run folder's `steps.tsv` has the seconds per step, and the job's own logs or time reports may have more. Scale by the amount of work: a run over 19 inputs that took 120 minutes is about 6.3 minutes per input.
2. **A related job on the same machine:** the same tool on other inputs, or a similar model. Scale by size (input length, model size), and say so.
3. **The notes or the user:** a time written in a handoff note or issue, or the user's guess.
4. **Nothing:** say there is no estimate. Make the step `checkpoints` if the job can resume, and put it last; a `whole` step with no estimate needs the user's choice.

Then:

- **Time measured elsewhere doesn't carry over:** a time from another machine, or from a run that shared the machine with other heavy work, is a guess.
- **Guesses need more slack:** when an estimate is a guess, leave more of the window free than usual.
- **A resumed job:** estimate only the work left, such as the inputs without a finished marker.
- **First run of a step:** the first run may download or build things that later runs reuse. Do that ahead of time, or add it to the estimate.
