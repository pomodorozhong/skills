#!/bin/bash
# Disposable run: <one line on what this run is for; README.md has the details>.
#
# This folder is the run. It holds this script, README.md, run.log and the report files. Each step writes to the
# output folder it names: out/<step>/ for outputs new to this run, or a project's own output folder it adds to.
#
#   ./run.sh                 run the steps, or resume after a stop (steps that finished are skipped)
#   ./run.sh --dry-run       print the lines and report a run would print, at the times it expects; run no step
#                            (exit 1 if a step isn't ready)
#   ./run.sh --progress      print each step as done, running, to do, or failed or skipped in the attempt running
#                            now, and the expected end; for the running step, its last output, its files and what
#                            stopping it now would lose; run nothing
#   Ctrl-C                   stop now; the step running is stopped and the report printed; run again to resume.
#                            A step still going STOP_GRACE seconds later, or at a second Ctrl-C, is killed
#
# The steps were chosen to fit the time you said you'd be away, but nothing stops the run at that time: it runs
# until every step is done, or until you stop it.
#
# Steps run one after another, in the order below, and a failed or skipped step doesn't stop the ones after it.
# Each step is `whole` (stopping it loses all its work) or `checkpoints` (it saves progress as it goes and a rerun
# continues). Whole steps go first and checkpointed steps last, so stopping the run early loses little.
#
# Report files, kept across attempts so a resumed run is reported whole (delete them to start the report over):
#   steps.tsv     one line per step outcome: attempt, step, status, seconds, start, end (epoch), output folder
#   attempts.tsv  one line per attempt: attempt, start, end (epoch); written when the attempt starts and its end
#                 moved on after each step, so an attempt cut off by a crash or a reboot still counts
#   report.txt    the last report with every attempt; the terminal shows only each step's newest result
# While a run is going, `running` holds its process and attempt and `current` the step it is on; --progress
# reads them, and a second ./run.sh refuses to start.
set -u

export RUN_DIR=$(cd "$(dirname "$0")" && pwd)  # steps can read it too
cd "$RUN_DIR"

STOP_GRACE=10  # seconds a step gets to end after Ctrl-C before it is killed; a second Ctrl-C kills it at once
usage() {  # the usage lines at the top, with their continuation lines
    sed -n '/^#   \.\/run\.sh /,/^#$/p' "$0" | sed -e '/^#$/d' -e 's/^# //' -e "s/STOP_GRACE/$STOP_GRACE/" >&2
    exit 2
}
MODE=run
while [ $# -gt 0 ]; do
    case $1 in
        --dry-run) MODE=dry-run; shift ;;
        --progress) MODE=progress; shift ;;
        *) usage ;;
    esac
done

at() {  # at +FORMAT EPOCH, on macOS and Linux
    date -r "$2" "$1" 2>/dev/null || date -d "@$2" "$1"
}

attempt=$(( $( [ -f attempts.tsv ] && wc -l < attempts.tsv || echo 0) + 1 ))
attempt_start=$(date +%s)
run_start=$( [ -f attempts.tsv ] && head -1 attempts.tsv | cut -f2 || echo "$attempt_start")
READY_NAMES=() READY_CHECKS=() READY_AFTER=() READY_AT_START=() WOULD_RUN="|" STOPPING=0 CURRENT="" virtual_now=$attempt_start
STEP_NO=0 NOT_READY=0 TO_DO=0 RUN_PID="" CUR_NAME="" CUR_BEGUN=0 DRY_ROWS="" FORCE=0

duration() {  # 12360 -> 3h26m, 125 -> 2m05s, 9 -> 9s
    local s=$1
    if [ "$s" -ge 3600 ]; then printf "%dh%02dm" $((s / 3600)) $((s % 3600 / 60))
    elif [ "$s" -ge 60 ]; then printf "%dm%02ds" $((s / 60)) $((s % 60))
    else printf "%ds" "$s"; fi
}

clock() {  # epoch -> 09:32, or "Fri 09:32" when it isn't the day the run started
    if [ "$(at +%F "$1")" = "$(at +%F "$run_start")" ]; then at +%H:%M "$1"; else at "+%a %H:%M" "$1"; fi
}

record() {  # record STEP STATUS SECONDS START END OUTPUT
    printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" "$attempt" "$@" >> steps.tsv
}

ok() {  # ok STEP: the step finished in this or an earlier attempt (in --dry-run, also: it would run)
    case $WOULD_RUN in *"|$1|"*) return 0 ;; esac
    [ -f steps.tsv ] && awk -F'\t' -v n="$1" '$2 == n && $3 == "ok" { found = 1 } END { exit !found }' steps.tsv
}

ready() {  # ready STEP [after EARLIER] CHECK...: run STEP only if CHECK succeeds when its turn comes; quick checks
    # that change nothing. `after EARLIER` says the check tests something step EARLIER changes, so a dry run can't
    # test it yet; `ok EARLIER` always counts as after EARLIER. A check without it is also run when the run starts.
    local name=${1-} after="" at_start=""
    local usage="ready $name: write ready STEP [after EARLIER] CHECK..., or ready STEP ok EARLIER"
    [ $# -ge 2 ] || { echo "$usage" >&2; exit 2; }
    shift
    if [ "$1" = after ]; then
        [ $# -ge 3 ] || { echo "$usage" >&2; exit 2; }
        after=$2; shift 2
    elif [ "$1" = ok ]; then
        [ $# -ge 2 ] || { echo "$usage" >&2; exit 2; }
        after=$2
    fi
    READY_NAMES+=("$name")
    READY_CHECKS+=("$(quote "$@")")
    READY_AFTER+=("$after")
    if [ "$MODE" = run ] && [ -z "$after" ]; then
        if "$@" > /dev/null 2>&1; then at_start=yes; else at_start=no; fi
    fi
    READY_AT_START+=("$at_start")
}

is_ready() {  # is_ready STEP: every check registered for STEP succeeds now
    # Sets NOT_READY_WHY: "bug" when a check that passed as the run started fails now. Nothing declared that an
    # earlier step changes what it tests, so the script is likely wrong (as when a step moves away what a later
    # step's check looks for); the step is still skipped, so the steps after it run, but the report flags it.
    local i=0 after
    NOT_READY_WHY=""
    while [ $i -lt ${#READY_NAMES[@]} ]; do
        if [ "${READY_NAMES[$i]}" = "$1" ]; then
            after=${READY_AFTER[$i]}
            if [ "$MODE" = dry-run ] && [ -n "$after" ] && case $WOULD_RUN in *"|$after|"*) true ;; *) false ;; esac; then
                echo "-- $1: checked only at its turn, after \"$after\" runs (${READY_CHECKS[$i]})"
            elif ! eval "${READY_CHECKS[$i]}" > /dev/null 2>&1; then
                echo "-- $1: not ready (${READY_CHECKS[$i]})"
                if [ "${READY_AT_START[$i]}" = yes ]; then
                    NOT_READY_WHY=bug
                    echo "-- $1: this check passed when the run started, and no step was declared to change it" \
                        "(ready \"$1\" after ...): likely a mistake in run.sh"
                fi
                return 1
            fi
        fi
        i=$((i + 1))
    done
}

quote() {  # print the arguments as a command to copy: plain words as they are, the rest in single quotes
    local arg out=""
    for arg in "$@"; do
        case $arg in
            "" | *[!A-Za-z0-9_./:=@%+,-]*) arg="'$(printf '%s' "$arg" | sed "s/'/'\\\\''/g")'" ;;
        esac
        out="$out $arg"
    done
    printf '%s' "${out# }"
}

last_row() {  # last_row STEP: the step's latest line in steps.tsv, leaving out attempts that never reached it
    [ -f steps.tsv ] && awk -F'\t' -v n="$1" '$2 == n && $3 != "not started (run stopped)" { row = $0 }
        END { if (row != "") print row }' steps.tsv
}

dry_run_step() {  # dry_run_step NAME OUTPUT MINUTES KIND COMMAND...: the lines a run would print, without running
    local name=$1 output=$2 minutes=$3 kind=$4; shift 4
    if ok "$name"; then echo "-- $name: finished in an earlier attempt, skipping"; return 0; fi
    case $output in /*) ;; *) output="$RUN_DIR/$output" ;; esac
    [ -d "$output" ] && output=$(cd "$output" && pwd)
    if ! is_ready "$name"; then
        echo "-- $(clock "$virtual_now") $name: skipped (not ready)"
        dry_record "$name" "skipped (not ready)" 0 "$output"
        NOT_READY=$((NOT_READY + 1))
        return 1
    fi
    echo "== $(clock "$virtual_now") $name ($kind, about $minutes min) -> $output"
    dry_record "$name" "would run" $((minutes * 60)) "$output"
    WOULD_RUN="$WOULD_RUN$name|"
}

dry_record() {  # dry_record STEP STATUS SECONDS OUTPUT: a steps.tsv line kept in memory, and the clock moved on
    DRY_ROWS="$DRY_ROWS$(printf "%s\t%s\t%s\t%s\t%s\t%s\t%s" "$attempt" "$1" "$2" "$3" "$virtual_now" \
        $((virtual_now + $3)) "$4")
"
    virtual_now=$((virtual_now + $3))
}

all_rows() {  # every step outcome: steps.tsv, plus in a dry run the lines it expects to add
    [ -f steps.tsv ] && cat steps.tsv
    [ -n "$DRY_ROWS" ] && printf "%s" "$DRY_ROWS"
    return 0
}

# Modification time in epoch seconds: GNU stat (Linux) takes -c %Y; macOS stat rejects -c and takes -f %m. Try GNU
# first, because GNU stat accepts -f too but reads it as "report on the file system".
if stat -c %Y . > /dev/null 2>&1; then MTIME_ARGS="-c %Y"; else MTIME_ARGS="-f %m"; fi

mtime() {  # mtime FILE...: modification times in epoch seconds, on macOS and Linux
    stat $MTIME_ARGS "$@" 2> /dev/null
}

files_in() {  # files_in FOLDER: how many files are under FOLDER, and the newest one's modification time
    find "$1" -type f -exec stat $MTIME_ARGS {} + 2> /dev/null \
        | sort -n | awk '{ n++; t = $1 } END { print n + 0, t + 0 }'
}

last_output() {  # last_output STEP: the last line the step printed, from run.log
    [ -f run.log ] && awk -v h=" $1 (" '
        index($0, "== ") == 1 && index($0, h) { found = 1; line = ""; next }
        found && $0 != "" { line = $0 }
        END { print substr(line, 1, 100) }' run.log
}

progress_step() {  # progress_step NAME OUTPUT MINUTES KIND
    local name=$1 output=$2 minutes=$3 kind=$4 row a n status secs begun end now=$(date +%s) took line count newest
    case $output in /*) ;; *) output="$RUN_DIR/$output" ;; esac
    if [ -n "$RUN_PID" ] && [ "$name" = "$CUR_NAME" ]; then
        took=$((now - CUR_BEGUN)) end=$((CUR_BEGUN + minutes * 60))
        if [ "$now" -gt "$end" ]; then
            printf "  %-8s %-30s %-11s for %s, %s over its %s min estimate\n" running "$name" "$kind" \
                "$(duration "$took")" "$(duration $((now - end)))" "$minutes"
            end=$now
        else
            printf "  %-8s %-30s %-11s for %s of about %s min, about %s left, expected end %s\n" running "$name" \
                "$kind" "$(duration "$took")" "$minutes" "$(duration $((end - now)))" "$(clock "$end")"
        fi
        line=$(last_output "$name")
        if [ -n "$line" ]; then
            printf "  %-8s last output %s ago: %s\n" "" "$(duration $((now - $(mtime run.log))))" "$line"
        else
            printf "  %-8s no output yet\n" ""
        fi
        read -r count newest <<< "$(files_in "$output")"
        if [ "$count" -gt 0 ]; then
            printf "  %-8s %s file(s) in %s, newest written %s ago\n" "" "$count" "$output" "$(duration $((now - newest)))"
        else
            printf "  %-8s no files yet in %s\n" "" "$output"
        fi
        if [ "$kind" = whole ]; then
            printf "  %-8s stopping now loses all %s of its work: ./run.sh starts it over\n" "" "$(duration "$took")"
        else
            printf "  %-8s stopping now loses only the work since its last save: ./run.sh continues from there\n" ""
        fi
        virtual_now=$end CUR_NAME="" TO_DO=$((TO_DO + 1))
        return 0
    fi
    if ok "$name"; then
        row=$(awk -F'\t' -v n="$name" '$2 == n && $3 == "ok" { row = $0 } END { print row }' steps.tsv)
        IFS=$'\t' read -r a n status secs begun end _ <<< "$row"
        printf "  %-8s %-30s %-11s took %s (estimate %s min), ended %s\n" done "$name" "$kind" "$(duration "$secs")" \
            "$minutes" "$(clock "$end")"
        return 0
    fi
    row=$(last_row "$name")
    status="" a=""
    [ -n "$row" ] && IFS=$'\t' read -r a n status _ <<< "$row"
    if [ -n "$RUN_PID" ] && [ "$a" = "$run_attempt" ]; then  # failed or skipped in this attempt: not coming back to it
        printf "  %-8s %-30s %-11s %s in this attempt; the next ./run.sh retries it\n" "${status%% *}" "$name" "$kind" \
            "$status"
        return 0
    fi
    TO_DO=$((TO_DO + 1))
    if [ -n "$RUN_PID" ] && [ -z "$CUR_NAME" ]; then
        end=$((virtual_now + minutes * 60))
        printf "  %-8s %-30s %-11s about %s min, %s -> %s%s\n" "to do" "$name" "$kind" "$minutes" \
            "$(clock "$virtual_now")" "$(clock "$end")" "${status:+ (last try: $status)}"
        virtual_now=$end
    else
        printf "  %-8s %-30s %-11s about %s min%s\n" "to do" "$name" "$kind" "$minutes" "${status:+ (last try: $status)}"
    fi
}

progress_end() {
    echo
    if [ -n "$RUN_PID" ]; then
        if [ "$TO_DO" -gt 0 ]; then echo "Expected end: $(clock "$virtual_now"), in about $(duration $((virtual_now - $(date +%s))))."; fi
    elif [ "$TO_DO" -gt 0 ]; then
        echo "Not running. $TO_DO step(s) to do; ./run.sh resumes."
    else
        echo "All steps done."
    fi
    echo "Log: $RUN_DIR/run.log"
}

dry_run_end() {  # print the report a run would end with, then exit 1 if a step isn't ready
    [ $? = 2 ] && exit 2  # a `ready` or `step` line is written wrong; it said how
    report
    if [ "$NOT_READY" -gt 0 ]; then exit 1; fi
    exit 0
}

flagged_steps() {  # the steps whose newest result is a skip by a likely mistake in run.sh, one per line
    all_rows | awk -F'\t' '$3 != "not started (run stopped)" { if (!($2 in row)) order[++n] = $2; row[$2] = $3 }
        END { for (i = 1; i <= n; i++) if (row[order[i]] ~ /^skipped \(ready at start/) print order[i] }'
}

notify_end() {  # a Mac notification when the run ends, saying if a step was skipped by a likely mistake in run.sh
    local title="Run finished"
    [ -n "$(flagged_steps)" ] && title="Run finished, a step was skipped: check run.sh"
    command -v osascript > /dev/null && osascript -e "display notification \"$(basename "$RUN_DIR")\" with title \"$title\"" 2> /dev/null
    return 0
}

stop_step() {  # stop the running step and everything it started; CONT wakes a stopped one so it gets the TERM
    # With FORCE=1 (a second Ctrl-C, or the step outlived STOP_GRACE), KILL instead: a step can ignore TERM, not KILL.
    [ -n "$CURRENT" ] || return 0
    if [ "$FORCE" = 1 ]; then
        kill -KILL -- "-$CURRENT" 2>/dev/null || kill -KILL "$CURRENT" 2>/dev/null
        return 0
    fi
    kill -TERM -- "-$CURRENT" 2>/dev/null || kill -TERM "$CURRENT" 2>/dev/null
    kill -CONT -- "-$CURRENT" 2>/dev/null || kill -CONT "$CURRENT" 2>/dev/null
}

attempt_end() {  # attempt_end EPOCH: set this attempt's end time in attempts.tsv
    awk -F'\t' -v OFS='\t' -v a="$attempt" -v e="$1" '$1 == a { $3 = e } { print }' attempts.tsv > attempts.tsv.new \
        && mv attempts.tsv.new attempts.tsv
}

step() {  # step NAME OUTPUT_DIR MINUTES whole|checkpoints COMMAND...  (COMMAND sees STEP_OUT, its output folder)
    # COMMAND reads no input: a question it asks gets end-of-input instead of waiting for someone who is away.
    local name=$1 output=$2 minutes=$3 kind=$4 now begun status label="" stop_at=""; shift 4
    case $kind in whole|checkpoints) ;; *) echo "step $name: kind must be whole or checkpoints" >&2; exit 2 ;; esac
    STEP_NO=$((STEP_NO + 1))
    [ "$MODE" = dry-run ] && { dry_run_step "$name" "$output" "$minutes" "$kind" "$@"; return; }
    [ "$MODE" = progress ] && { progress_step "$name" "$output" "$minutes" "$kind"; return; }
    if ok "$name"; then echo "-- $name: finished in an earlier attempt, skipping"; return 0; fi
    now=$(date +%s)
    if [ "$STOPPING" = 1 ]; then label="not started (run stopped)"
    elif ! is_ready "$name"; then
        label="skipped (not ready)"
        [ "$NOT_READY_WHY" = bug ] && label="skipped (ready at start, not now)"
    fi
    case $output in /*) ;; *) output="$RUN_DIR/$output" ;; esac
    if [ -n "$label" ]; then  # a step that doesn't start gets no output folder, so nothing looks half done
        echo "-- $(date +%H:%M) $name: $label"
        record "$name" "$label" 0 "$now" "$now" "$output"
        return 1
    fi
    mkdir -p "$output" && output=$(cd "$output" && pwd)
    echo "== $(date +%H:%M) $name ($kind, about $minutes min) -> $output"
    begun=$(date +%s)
    printf "%s\t%s\n" "$name" "$begun" > current
    STEP_OUT=$output "$@" < /dev/null &
    CURRENT=$!
    while kill -0 "$CURRENT" 2>/dev/null; do  # after Ctrl-C, wait for the step to end, then kill it if it doesn't
        if [ "$STOPPING" = 1 ] && [ -z "$stop_at" ]; then label="stopped by you"; stop_step; stop_at=$(date +%s); fi
        if [ -n "$stop_at" ] && [ "$FORCE" = 0 ] && [ $(($(date +%s) - stop_at)) -ge "$STOP_GRACE" ]; then FORCE=1; fi
        if [ "$FORCE" = 1 ]; then
            echo "-- $name: still going after Ctrl-C, killed"
            stop_step
            break
        fi
        sleep 1
    done
    wait "$CURRENT" 2>/dev/null
    status=$?
    CURRENT=""
    rm -f current
    if [ -z "$label" ]; then  # the Ctrl-C trap may have stopped the step before the loop saw STOPPING
        if [ $status -eq 0 ]; then label=ok
        elif [ "$STOPPING" = 1 ]; then label="stopped by you"
        else label="failed ($status)"; fi
    fi
    [ "$label" != ok ] && [ "$label" != "failed ($status)" ] && [ "$kind" = checkpoints ] && label="$label; resumes"
    now=$(date +%s)
    record "$name" "$label" $((now - begun)) "$begun" "$now" "$output"
    attempt_end "$now"
    [ "$label" = ok ]
}

report() {  # print the report, newest result per step; in a run, first record this attempt and keep the full history
    local now=$(date +%s) total=0 attempts=0 a begun end
    if [ "$MODE" = run ]; then attempt_end "$now"; fi
    [ -f attempts.tsv ] && attempts=$(wc -l < attempts.tsv | tr -d ' ')
    [ -f attempts.tsv ] && while IFS=$'\t' read -r a begun end; do total=$((total + end - begun)); done < attempts.tsv
    if [ "$MODE" = dry-run ]; then  # count this attempt as the run would, ending when the dry run expects
        now=$virtual_now attempts=$((attempts + 1)) total=$((total + virtual_now - attempt_start))
    fi
    if [ "$MODE" = run ]; then report_text history > report.txt; fi
    report_text newest
}

report_text() {  # report_text newest|history: one line per step with its newest result, or one per attempt
    local view=$1 flagged a name status secs begun end output width=30
    echo
    echo "Run report: $(basename "$RUN_DIR")$( [ "$MODE" = dry-run ] && echo " (dry run: expected)")"
    flagged=$(flagged_steps)
    if [ -n "$flagged" ]; then
        echo "  CHECK run.sh: these steps were ready when the run started but not at their turn, so they were skipped."
        echo "  An earlier step likely changed what their check tests. Fix the check and run ./run.sh again:"
        printf '%s\n' "$flagged" | sed 's/^/    /'
    fi
    printf "  %-*s %-34s %8s %10s\n" $width "Step" "Status" "Took" "Ended"
    if [ "$view" = newest ]; then
        all_rows | awk -F'\t' '!($2 in row) { order[++n] = $2 } { row[$2] = $0 } END { for (i = 1; i <= n; i++) print row[order[i]] }'
    else
        all_rows
    fi | while IFS=$'\t' read -r a name status secs begun end output; do
        [ "$view" = history ] && [ "$attempts" -gt 1 ] && name="$name (try $a)"
        printf "  %-*s %-34s %8s %10s\n" $width "$name" "$status" "$(duration "$secs")" "$(clock "$end")"
    done
    if [ "$attempts" -gt 0 ]; then
        printf "  %-*s %-34s %8s %10s\n" $width "Total" "" "$(duration "$total")" "$(at +%H:%M "$now")"
        echo "  Started $(at '+%a %H:%M' "$run_start"); $attempts attempt(s); the total counts running time only"
    fi
    echo "  Outputs:"
    all_rows | awk -F'\t' '!seen[$2]++ { print $2 "\t" $7 "\t" $3 }' | while IFS=$'\t' read -r name output status; do
        printf "    %-30s %s%s\n" "$name" "$output" "$( [ -d "$output" ] || [ "$status" = "would run" ] || echo " (not created)")"
    done
    if [ "$view" = newest ] && [ "$MODE" = run ]; then
        echo "  Every attempt: $RUN_DIR/report.txt"
    fi
}

is_this_run() {  # is_this_run PID: the process is alive and runs this script, not one that got the PID after a reboot
    local command
    kill -0 "$1" 2> /dev/null || return 1
    command=$(ps -o command= -p "$1" 2> /dev/null)
    [ -n "$command" ] || return 0  # no ps, or one without -o or -p: being alive has to do
    case $command in *"$(basename "$0")"*) return 0 ;; *) return 1 ;; esac
}

if [ -f running ]; then  # a run is going if its process is still alive; a `running` file left by a crash is stale
    read -r RUN_PID run_attempt run_since < running
    is_this_run "$RUN_PID" || RUN_PID=""
fi
if [ "$MODE" = run ]; then
    if [ -n "$RUN_PID" ]; then
        echo "Already running since $(clock "$run_since") (process $RUN_PID). ./run.sh --progress shows how far it got." >&2
        exit 1
    fi
    printf "%s\t%s\t%s\n" $$ "$attempt" "$attempt_start" > running
    printf "%s\t%s\t%s\n" "$attempt" "$attempt_start" "$attempt_start" >> attempts.tsv
    rm -f current
    exec > >(tee -a run.log) 2>&1
    set -m  # each step runs in its own process group, so stopping it stops everything it started
    # A second Ctrl-C only sets FORCE: the step's loop then kills the step and logs it, without missing the
    # log line when the killed step is gone before the loop looks again.
    trap 'if [ "$STOPPING" = 1 ]; then FORCE=1; else STOPPING=1; stop_step; fi' INT TERM
    trap 'rm -f running current; report; notify_end' EXIT
    command -v caffeinate > /dev/null && { caffeinate -i -w $$ & }  # keep the Mac awake while this runs
    echo "== $(date '+%F %H:%M') attempt $attempt"
elif [ "$MODE" = dry-run ]; then
    trap dry_run_end EXIT
    echo "== $(date '+%F %H:%M') attempt $attempt (dry run)"
else
    trap progress_end EXIT
    if [ -n "$RUN_PID" ]; then
        [ -f current ] && IFS=$'\t' read -r CUR_NAME CUR_BEGUN < current
        virtual_now=$(date +%s)
        echo "$(basename "$RUN_DIR") at $(date +%H:%M): running since $(clock "$run_since") (attempt $run_attempt)"
    else
        echo "$(basename "$RUN_DIR") at $(date +%H:%M): not running"
    fi
fi

# ---- steps: readiness checks first, then the steps in order; whole steps first, checkpointed steps last
# Example (replace): a step that can't be stopped without losing its work, then one that resumes where it stopped.
ready "Train the small model" test -d "$RUN_DIR"
ready "Score every input" ok "Train the small model"
step "Train the small model" out/train 45 whole sh -c 'sleep 2; echo done > "$STEP_OUT/model.txt"'
step "Score every input" out/scores 90 checkpoints sh -c 'sleep 1; touch "$STEP_OUT/scores.json"'
