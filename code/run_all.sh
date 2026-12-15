#!/bin/sh
# Every gate, in the one order that is safe, with a single verdict at the end.
#
# The ordering is not cosmetic. test_checks.py deliberately corrupts a submission and
# overwrites eval_results.json and validation_report.csv as it goes, so it must never run
# last: the clean evaluation is re-run after it, by this script, not by a reader who
# remembers to. eval_independent.py reports mismatches and exits 0 on purpose -- the
# mismatch is its deliverable, not its error -- so the gating on it happens here.
#
#   sh run_all.sh
#
# Runs from this directory whether it sits in a checkout or in the extracted archive.

set -u
cd "$(dirname "$0")" || exit 1

PY="${PYTHON:-}"
if [ -z "$PY" ]; then
    for candidate in python3 python py; do
        if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
    done
fi
[ -n "$PY" ] || { echo "FAIL: no python interpreter found (set PYTHON=...)"; exit 1; }

# Generated artifacts sit beside dataset/, which is the checkout root in the repository
# and the extraction directory in the archive. Ask the code where that is.
ROOTDIR=$("$PY" -c "import sys; sys.path.insert(0, '.'); import tools; print(tools.ROOT)") || {
    echo "FAIL: cannot locate the dataset directory"; exit 1; }

LOG="$(mktemp)"
trap 'rm -f "$LOG"' EXIT
START=$(date +%s)
STEP=0

# run <label> <command...>: quiet unless it fails, and nothing continues past a failure
run() {
    label="$1"; shift
    STEP=$((STEP + 1))
    "$@" >"$LOG" 2>&1
    status=$?
    [ "$status" -eq 0 ] && return 0
    echo "FAIL: step $STEP $label (exit $status)"
    echo "--- output ---"
    cat "$LOG"
    exit 1
}

# a. the plan
run "plan" "$PY" main.py
rows=$("$PY" -c "import csv,sys; csv.field_size_limit(10**7); print(sum(1 for _ in csv.DictReader(open(sys.argv[1],encoding='utf-8'))))" "$ROOTDIR/output.csv") || { echo "FAIL: step 1 plan (output.csv unreadable)"; exit 1; }
[ "$rows" = "500" ] || { echo "FAIL: step 1 plan (output.csv has $rows rows, expected 500)"; exit 1; }
echo "PASS: plan (output.csv, $rows rows)"

# b. the six checks
run "evaluation" "$PY" evaluation/main.py
summary=$("$PY" -c "
import json
import sys
d = json.load(open(sys.argv[1], encoding='utf-8'))['summary']
bad = sorted(k for k, v in d['checks'].items() if v['failed'])
print('%d/%d' % (d['cases_passing_all_checks'], d['cases_evaluated']), ','.join(bad) or '-')" "$ROOTDIR/eval_results.json") || { echo "FAIL: step 2 evaluation (eval_results.json unreadable)"; exit 1; }
score=$(echo "$summary" | cut -d' ' -f1)
bad=$(echo "$summary" | cut -d' ' -f2)
if [ "$bad" != "-" ]; then
    echo "FAIL: evaluation ($score, failing checks: $bad)"
    sed -n '/| fail |/p' evaluation/evaluation.md | head -10
    exit 1
fi
echo "PASS: evaluation ($score)"

# c. the independent recomputation -- gated here, because it will not gate itself
run "independent check" "$PY" evaluation/eval_independent.py
verdict=$("$PY" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print('%d %d %d' % (d['matched'], d['mismatched'], d['not_recomputable']))" "$ROOTDIR/mismatch_report.json") || { echo "FAIL: step 3 independent check (mismatch_report.json unreadable)"; exit 1; }
matched=$(echo "$verdict" | cut -d' ' -f1)
mismatched=$(echo "$verdict" | cut -d' ' -f2)
skipped=$(echo "$verdict" | cut -d' ' -f3)
if [ "$mismatched" != "0" ]; then
    echo "FAIL: independent check ($mismatched mismatches)"
    "$PY" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
cases = d['mismatched_cases']
for b in cases[:10]:
    print('  %s %s %s: plan=%r recomputed=%r (spend \$%s, outcomes %r, %s)' % (
        b['case_id'], b['ad_variant_id'], b['field'], b['agent_value'],
        b['recomputed_value'], b['observed_spend_usd'], b['observed_outcomes'],
        b['outcome_status']))
if len(cases) > 10:
    print('  ... %d more in mismatch_report.json' % (len(cases) - 10))" "$ROOTDIR/mismatch_report.json"
    exit 1
fi
echo "PASS: independent check ($matched matched, 0 mismatched, $skipped not recomputable)"

# d. is the split the best one the constraints allow, or only a consistent one? This
# one exits nonzero by itself when a case is beatable.
run "efficiency" "$PY" evaluation/eval_efficiency.py
eff=$("$PY" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))['verdicts']
print('%d optimal, %d declined, %d suboptimal' % (d.get('optimal', 0), d.get('declined', 0),
                                                  d.get('suboptimal', 0)))" "$ROOTDIR/efficiency_report.json") || { echo "FAIL: step $STEP efficiency (efficiency_report.json unreadable)"; exit 1; }
echo "PASS: efficiency ($eff)"

# e. fifty adversarial cases the dataset does not contain, each with its expected
# allocation written before the allocator runs.
run "stress" "$PY" evaluation/stress_allocator.py
stress=$("$PY" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
print('%d/%d' % (d['matched'], d['cases']))" "$ROOTDIR/stress_test_report.json") || { echo "FAIL: step $STEP stress (stress_test_report.json unreadable)"; exit 1; }
echo "PASS: stress ($stress synthetic cases match their stated answer)"

# f. the 37 published sample plans, compared to the published worked answers. This also
# writes sample_run.csv, which step (f) needs: the mutation harness corrupts that rather
# than the scored submission.
run "sample oracle" "$PY" main.py --sample
run "sample oracle" "$PY" evaluation/compare_samples.py
oracle=$("$PY" -c "
import re, sys
text = open(sys.argv[1], encoding='utf-8', errors='replace').read()
pairs = re.findall(r'match:\s*(\d+)\s*/\s*(\d+)', text)
if len(pairs) != 2 or any(a != b for a, b in pairs):
    print('MISMATCH ' + text.strip()[-300:])
else:
    print('%s/%s plans, %s/%s metric entries' % (pairs[0] + pairs[1]))" "$LOG")
case "$oracle" in
    MISMATCH*) echo "FAIL: step $STEP sample oracle"; cat "$LOG"; exit 1 ;;
esac
echo "PASS: sample oracle ($oracle)"

# g. one narrated trace per case, each halting if it disagrees with the allocator
run "traces" "$PY" evaluation/make_traces.py
traces=$(find evaluation/traces -name '*.txt' | wc -l | tr -d ' ')
[ "$traces" = "500" ] || { echo "FAIL: step 4 traces ($traces written, expected 500)"; exit 1; }
echo "PASS: traces ($traces cases narrated, no halts)"

# h. mutation testing -- corrupts eval_results.json and validation_report.csv
run "mutations" "$PY" evaluation/test_checks.py
fired=$(grep -c '^ok ' "$LOG" || true)
echo "PASS: mutations ($fired violations fire the right check)"
rm -rf evaluation/_test_tmp

# i. restore the clean evaluation that step (e) overwrote. Enforced, not documented.
run "evaluation (restored)" "$PY" evaluation/main.py
final=$("$PY" -c "
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))['summary']
bad = sorted('%s:%d' % (k, v['failed']) for k, v in d['checks'].items() if v['failed'])
print('%d %d %s' % (d['cases_passing_all_checks'], d['cases_evaluated'],
                    ','.join(bad) or '-'))" "$ROOTDIR/eval_results.json") || { echo "FAIL: step 6 evaluation (restored) (eval_results.json unreadable)"; exit 1; }
passing=$(echo "$final" | cut -d' ' -f1)
total=$(echo "$final" | cut -d' ' -f2)
failing=$(echo "$final" | cut -d' ' -f3)
if [ "$passing" != "$total" ]; then
    echo "FAIL: evaluation (restored) ($passing/$total, failing checks: $failing)"
    exit 1
fi
echo "PASS: evaluation (restored) ($passing/$total)"

# j. the module selfchecks, which until now only ran if someone executed the module by
# hand. Assertions that never execute are not verification, they are documentation.
for mod in compose intent test_feasibility evaluation/independent; do
    run "selfcheck $mod" "$PY" "$mod.py"
done
for mod in evaluation/eval_efficiency evaluation/eval_independent; do
    run "selfcheck $mod" "$PY" "$mod.py" --selfcheck
done
run "selfcheck agent" "$PY" test_agent.py
echo "PASS: selfchecks (7 modules assert their own behaviour)"

# k. the justification text itself: empty, generic or contradicting its own fields.
# Reads output.csv only, so it is safe here, after the restore.
run "justifications" "$PY" evaluation/eval_justifications.py
just=$(grep -o '^[0-9]* rows, [0-9]* failed, [0-9]* distinct sentence shapes' "$LOG")
echo "PASS: justifications (${just:-checked})"

ELAPSED=$(( $(date +%s) - START ))
echo "ALL PASS in ${ELAPSED}s"
[ "$ELAPSED" -le 60 ] || echo "NOTE: that is over the 60s budget"
