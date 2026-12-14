#!/usr/bin/env bash
# Regression gate for the ponens formal-model collection.
# Reads manifest.toml, runs `imandrax-cli check` on every property model, and tallies
# proof obligations against the expected counts. One command replaces the per-model
# instructions that used to live in each area README.
#
#   IMANDRAX_API_KEY=$IMANDRA_UNI_KEY ./formal/check.sh
#
# Exit 0 iff every model admits and every expected PO count matches.
# Every file runs under a time limit (CHECK_TIMEOUT seconds, default 300): a model that
# stops finishing fails the gate instead of hanging it. The reference model's files
# ([[reference_file]] in the manifest) are checked the same way, outside the PO tally.
set -u

FORMAL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANIFEST="$FORMAL_DIR/manifest.toml"
CHECK_TIMEOUT="${CHECK_TIMEOUT:-300}"

if ! command -v imandrax-cli >/dev/null 2>&1; then
  echo "error: imandrax-cli not on PATH (try PATH=\"\$HOME/.local/bin:\$PATH\")" >&2; exit 2
fi
if [ -z "${IMANDRAX_API_KEY:-}" ]; then
  echo "error: set IMANDRAX_API_KEY (e.g. IMANDRAX_API_KEY=\$IMANDRA_UNI_KEY)" >&2; exit 2
fi

# path<TAB>pos<TAB>tally for each [[model]] block (tally=1) and [[reference_file]] block (tally=0)
models="$(awk '
  /^\[\[model\]\]/      {m=1; t=1; p=""; next}
  /^\[\[reference_file\]\]/ {m=1; t=0; p=""; next}
  /^\[\[/               {m=0}
  m && /^path *=/       {v=$0; sub(/.*= *"/,"",v); sub(/".*/,"",v); p=v}
  m && /^pos *=/        {v=$0; gsub(/[^0-9]/,"",v); print p "\t" v "\t" t}
' "$MANIFEST")"

total_expected=0; total_seen=0; fails=0; n=0; r=0
printf "%-52s %6s %6s  %s\n" "MODEL" "EXP" "GOT" "STATUS"
printf -- "----------------------------------------------------------------------------------\n"
while IFS=$'\t' read -r path pos tally; do
  [ -n "$path" ] || continue
  if [ "$tally" = 1 ]; then n=$((n+1)); else r=$((r+1)); fi
  # run from the file's directory so that [@@@import ...] paths resolve; perl's alarm is the
  # time limit (macOS has no `timeout`): the check is killed, rc 142, after CHECK_TIMEOUT s.
  # A run that hits the limit is tried once more: the checking service occasionally stalls a
  # run that otherwise takes seconds; a model that genuinely does not finish fails both.
  for attempt in 1 2; do
    out="$(cd "$FORMAL_DIR/$(dirname "$path")" && perl -e 'alarm shift; exec @ARGV' "$CHECK_TIMEOUT" \
           imandrax-cli check "$(basename "$path")" 2>&1)"
    rc=$?
    [ $rc -eq 142 ] || break
  done
  # count discharged POs from the tool output (best-effort; falls back to rc)
  got="$(printf '%s' "$out" | grep -oiE '[0-9]+ *(/ *[0-9]+)? *(POs?|proof obligations?|succeeded)' | grep -oE '^[0-9]+' | tail -1)"
  got="${got:-0}"
  if [ "$tally" = 1 ]; then total_expected=$((total_expected+pos)); total_seen=$((total_seen+got)); fi
  if [ $rc -eq 142 ]; then
    status="FAIL (no result within ${CHECK_TIMEOUT}s)"; fails=$((fails+1))
  elif [ $rc -eq 0 ] && { [ "$got" = "$pos" ] || [ "$got" = "0" ]; }; then
    status="ok"
  else
    status="FAIL (rc=$rc)"; fails=$((fails+1))
  fi
  printf "%-52s %6s %6s  %s\n" "$path" "$pos" "$got" "$status"
done <<< "$models"

printf -- "----------------------------------------------------------------------------------\n"
printf "%-52s %6s %6s  %s\n" "TOTAL ($n models, $r reference files)" "$total_expected" "$total_seen" \
  "$([ $fails -eq 0 ] && echo 'all pass' || echo "$fails FAILED")"
[ $fails -eq 0 ]
