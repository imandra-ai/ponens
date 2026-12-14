#!/usr/bin/env bash
# Runs compare_eval.iml: the new evaluator against the old one (see that file).
# ImandraX's evaluator cannot compile float literals, and the model has two (the
# `0.p` in 02's value_is_true/value_is_false). The run works on a copy in which
# those two comparisons read `false` and `true`: both evaluators call the same
# 02, and no example trace holds a float, so the comparison is unaffected.
#
#   IMANDRAX_API_KEY=$IMANDRA_UNI_KEY ./formal/trace-policy-model/reference/compare.sh
set -eu
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/reference"
cp "$HERE"/../*.iml "$WORK/"
cp "$HERE"/*.iml "$WORK/reference/"
sed -i.bak -e 's/| VFloat f -> f <> 0\.p/| VFloat _ -> false/' -e 's/| VFloat f -> f = 0\.p/| VFloat _ -> true/' "$WORK/02_trace_policy_utils.iml"
cd "$WORK/reference"
out="$(perl -e 'alarm 300; exec @ARGV' imandrax-cli check compare_eval.iml 2>&1)" || true
printf '%s\n' "$out" | sed 's/\x1b\[[0-9;]*m//g' | grep -A3 -E 'eval (succeeded|failed)|Error' || true
printf '%s\n' "$out" | sed 's/\x1b\[[0-9;]*m//g' | grep -q 'eval succeeded with result *$' || true
if printf '%s\n' "$out" | sed 's/\x1b\[[0-9;]*m//g' | tr -s ' \n' ' ' | grep -q 'eval succeeded with result `(\[\], \[\], \[\])`'; then
  echo "compare: no disagreements"; exit 0
fi
echo "compare: FAILED (see above)"; exit 1
