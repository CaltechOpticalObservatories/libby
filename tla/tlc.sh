#!/usr/bin/env bash
# Model check one scenario: tlc.sh <Spec>_<Model>.cfg [Invariant], using MC<Spec>.tla
# Given an invariant, pass only if TLC finds it violated, so the model keeps reproducing that bug
set -uo pipefail
cd "$(dirname "$0")"
cfg=$1 expected=${2:-}
out=$(java -XX:+UseParallelGC -cp "${TLA2TOOLS:?set TLA2TOOLS to tla2tools.jar}" tlc2.TLC \
    -config "$cfg" -workers auto -cleanup -metadir "${TMPDIR:-/tmp}/tlc-${cfg%.cfg}" "MC${cfg%%_*}.tla" 2>&1)
status=$?
echo "$out"
if [[ -z $expected ]]; then
    exit "$status"
fi
if grep -q "Invariant $expected is violated" <<<"$out"; then
    echo "OK: $expected violated as expected"
    exit 0
fi
echo "FAIL: expected TLC to find $expected violated (exit $status)"
exit 1
