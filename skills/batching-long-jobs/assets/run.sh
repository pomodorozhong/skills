#!/bin/bash
# Disposable run: <one line on what this run is for; README.md has the details>.
#
# This folder is the run. It holds this script, README.md, run.log and the report files. Each step writes to the
# output folder it names: out/<step>/ for outputs new to this run, or a project's own output folder it adds to.
#
#   ./run.sh                 run the steps, or resume after a stop (steps that finished are skipped)
#   ./run.sh --for 180       the same, with a deadline 180 minutes from now
#   ./run.sh --until 12:30   the same, with a deadline at 12:30 (tomorrow if that time has passed today)
#   ./run.sh --check         run only the readiness checks and print the plan with expected end times
#   ./run.sh --status        print the report so far, run nothing
#   Ctrl-C                   stop now; the step running is stopped and the report printed; run again to resume
#
# Steps run one after another, in the order below, and a failed or skipped step doesn't stop the ones after it.
# Each step is `whole` (stopping it loses all its work, so it only starts if it fits before the deadline and is
# never stopped by it) or `checkpoints` (it saves progress as it goes and a rerun continues, so it may start late
# and is stopped at the deadline). Put whole steps first and checkpointed steps last, so stopping the run early
# loses little.
#
# Report files, kept across attempts so a resumed run is reported whole (delete them to start the report over):
#   steps.tsv     one line per step outcome: attempt, step, status, seconds, start, end (epoch), output folder
#   attempts.tsv  one line per attempt: attempt, start, end (epoch)
#   report.txt    the last report printed
set -u

export RUN_DIR=$(cd "$(dirname "$0")" && pwd)  # steps can read it too
cd "$RUN_DIR"

usage() { grep -E '^#   (\./run\.sh|Ctrl-C)' "$0" | sed 's/^# //' >&2; exit 2; }
MODE=run UNTIL="" FOR=""
while [ $# -gt 0 ]; do
    case $1 in
        --until) [ $# -ge 2 ] || usage; UNTIL=$2; shift 2 ;;
        --for) [ $# -ge 2 ] || usage; FOR=$2; shift 2 ;;
        --check) MODE=check; shift ;;
        --status) MODE=status; shift ;;
        *) usage ;;
    esac
done

at() {  # at +FORMAT EPOCH, on macOS and Linux
    date -r "$2" "$1" 2>/dev/null || date -d "@$2" "$1"
}

deadline=${RUN_DEADLINE:-0}  # epoch seconds; RUN_DEADLINE is for tests
if [ -n "$FOR" ]; then
    case $FOR in *[!0-9]*|"") echo "--for takes whole minutes" >&2; exit 2 ;; esac
    deadline=$(( $(date +%s) + FOR * 60 ))
elif [ -n "$UNTIL" ]; then
    deadline=$(date -j -f "%Y-%m-%d %H:%M" "$(date +%F) $UNTIL" +%s 2>/dev/null || date -d "$UNTIL" +%s 2>/dev/null) \
        || { echo "--until takes a time such as 12:30" >&2; exit 2; }
    [ "$deadline" -gt "$(date +%s)" ] || deadline=$((deadline + 86400))
fi

attempt=$(( $( [ -f attempts.tsv ] && wc -l < attempts.tsv || echo 0) + 1 ))
attempt_start=$(date +%s)
run_start=$( [ -f attempts.tsv ] && head -1 attempts.tsv | cut -f2 || echo "$attempt_start")
READY_NAMES=() READY_CHECKS=() WOULD_RUN="|" STOPPING=0 CURRENT="" virtual_now=$attempt_start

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

ok() {  # ok STEP: the step finished in this or an earlier attempt (in --check, also: it would run)
    case $WOULD_RUN in *"|$1|"*) return 0 ;; esac
    [ -f steps.tsv ] && awk -F'\t' -v n="$1" '$2 == n && $3 == "ok" { found = 1 } END { exit !found }' steps.tsv
}

ready() {  # ready STEP CHECK...: run STEP only if CHECK succeeds when its turn comes; quick checks that change nothing
    local name=$1; shift
    READY_NAMES+=("$name")
    READY_CHECKS+=("$(printf '%q ' "$@")")
}

is_ready() {  # is_ready STEP: every check registered for STEP succeeds now
    local i=0
    while [ $i -lt ${#READY_NAMES[@]} ]; do
        if [ "${READY_NAMES[$i]}" = "$1" ] && ! eval "${READY_CHECKS[$i]}" > /dev/null 2>&1; then
            echo "-- $1: not ready (${READY_CHECKS[$i]% })"
            return 1
        fi
        i=$((i + 1))
    done
}

stop_step() {  # stop the running step and everything it started
    [ -n "$CURRENT" ] || return 0
    kill -TERM -- "-$CURRENT" 2>/dev/null || kill -TERM "$CURRENT" 2>/dev/null
}

step() {  # step NAME OUTPUT_DIR MINUTES whole|checkpoints COMMAND...  (COMMAND sees STEP_OUT, its output folder)
    local name=$1 output=$2 minutes=$3 kind=$4 now begun status label=""; shift 4
    case $kind in whole|checkpoints) ;; *) echo "step $name: kind must be whole or checkpoints" >&2; exit 2 ;; esac
    if ok "$name"; then echo "-- $name: finished in an earlier attempt, skipping"; return 0; fi
    now=$(date +%s)
    [ "$MODE" = check ] && now=$virtual_now
    if [ "$STOPPING" = 1 ]; then label="not started (run stopped)"
    elif ! is_ready "$name"; then label="skipped (not ready)"
    fi
    if [ -z "$label" ] && [ "$deadline" -gt 0 ]; then
        if [ "$now" -ge "$deadline" ]; then label="skipped (past deadline)"
        elif [ "$kind" = whole ] && [ $((now + minutes * 60)) -gt "$deadline" ]; then label="skipped (no time)"; fi
    fi
    if [ "$MODE" = check ]; then
        if [ -n "$label" ]; then printf "  %-30s %s\n" "$name" "$label"; return 1; fi
        local end=$((now + minutes * 60)) note=""
        [ "$kind" = checkpoints ] && [ "$deadline" -gt 0 ] && [ "$end" -gt "$deadline" ] && end=$deadline \
            && note=", stopped at the deadline"
        printf "  %-30s %-11s %6s min  %s -> %s%s\n" "$name" "$kind" "$minutes" "$(clock "$now")" "$(clock "$end")" "$note"
        virtual_now=$end WOULD_RUN="$WOULD_RUN$name|"
        return 0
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
    STEP_OUT=$output "$@" &
    CURRENT=$!
    while kill -0 "$CURRENT" 2>/dev/null; do
        if [ "$STOPPING" = 1 ]; then label="stopped by you"; stop_step; break; fi
        if [ "$deadline" -gt 0 ] && [ "$(date +%s)" -ge "$deadline" ] && [ "$kind" = checkpoints ]; then
            label="stopped at deadline"; stop_step; break
        fi
        sleep 1
    done
    wait "$CURRENT" 2>/dev/null
    status=$?
    CURRENT=""
    if [ -z "$label" ]; then
        if [ $status -eq 0 ]; then label=ok; else label="failed ($status)"; fi
    fi
    [ "$label" != ok ] && [ "$label" != "failed ($status)" ] && [ "$kind" = checkpoints ] && label="$label; resumes"
    record "$name" "$label" $(( $(date +%s) - begun )) "$begun" "$(date +%s)" "$output"
    [ "$label" = ok ]
}

report() {  # print the report (and keep it in report.txt); in a run, first record this attempt
    local now=$(date +%s) a name status secs begun end output total=0 attempts=0 width=30
    if [ "$MODE" = run ]; then printf "%s\t%s\t%s\n" "$attempt" "$attempt_start" "$now" >> attempts.tsv; fi
    [ -f attempts.tsv ] && attempts=$(wc -l < attempts.tsv | tr -d ' ')
    [ -f attempts.tsv ] && while IFS=$'\t' read -r a begun end; do total=$((total + end - begun)); done < attempts.tsv
    {
        echo
        echo "Run report: $(basename "$RUN_DIR")"
        printf "  %-*s %-32s %8s %10s\n" $width "Step" "Status" "Took" "Ended"
        [ -f steps.tsv ] && while IFS=$'\t' read -r a name status secs begun end output; do
            [ "$attempts" -gt 1 ] && name="$name (try $a)"
            printf "  %-*s %-32s %8s %10s\n" $width "$name" "$status" "$(duration "$secs")" "$(clock "$end")"
        done < steps.tsv
        if [ "$attempts" -gt 0 ]; then
            printf "  %-*s %-32s %8s %10s\n" $width "Total" "" "$(duration "$total")" "$(at +%H:%M "$now")"
            echo "  Started $(at '+%a %H:%M' "$run_start"); $attempts attempt(s); the total counts running time only"
        fi
        [ "$deadline" -gt 0 ] && echo "  Deadline $(clock "$deadline")"
        echo "  Outputs:"
        [ -f steps.tsv ] && awk -F'\t' '!seen[$2]++ { print $2 "\t" $7 }' steps.tsv | while IFS=$'\t' read -r name output; do
            printf "    %-30s %s%s\n" "$name" "$output" "$( [ -d "$output" ] || echo " (not created)")"
        done
        echo "  Report: $RUN_DIR/report.txt"
    } | if [ "$MODE" = run ]; then tee report.txt; else cat; fi
}

if [ "$MODE" = status ]; then report; exit 0; fi
if [ "$MODE" = run ]; then
    exec > >(tee -a run.log) 2>&1
    set -m  # each step runs in its own process group, so stopping it stops everything it started
    trap 'STOPPING=1; stop_step' INT TERM
    trap 'report; command -v osascript > /dev/null && osascript -e "display notification \"$(basename "$RUN_DIR")\" with title \"Run finished\"" 2> /dev/null' EXIT
    command -v caffeinate > /dev/null && { caffeinate -i -w $$ & }  # keep the Mac awake while this runs
    echo "== $(date '+%F %H:%M') attempt $attempt$( [ "$deadline" -gt 0 ] && echo ", deadline $(clock "$deadline")")"
else
    echo "Plan from $(date +%H:%M)$( [ "$deadline" -gt 0 ] && echo ", deadline $(clock "$deadline")"):"
fi

# ---- steps: readiness checks first, then the steps in order; whole steps first, checkpointed steps last
# Example (replace): a step that can't be stopped without losing its work, then one that resumes where it stopped.
ready "Train the small model" test -d "$RUN_DIR"
ready "Score every input" ok "Train the small model"
step "Train the small model" out/train 45 whole sh -c 'sleep 2; echo done > "$STEP_OUT/model.txt"'
step "Score every input" out/scores 90 checkpoints sh -c 'sleep 1; touch "$STEP_OUT/scores.json"'
