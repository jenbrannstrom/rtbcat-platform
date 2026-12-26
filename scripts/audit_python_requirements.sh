#!/usr/bin/env bash
# Resolve each installation profile independently. Keep output grouped by profile.
set -eu
results=$(mktemp -d)
trap 'rm -rf "$results"' EXIT
profiles=(requirements.txt requirements-ai.txt requirements-dev.txt requirements-mcp.txt)
pids=()
for profile in "${profiles[@]}"; do
  pip-audit --cache-dir "$results/$profile-cache" -r "$profile" >"$results/$profile.log" 2>&1 &
  pids+=("$!")
done

status=0
for i in "${!profiles[@]}"; do
  wait "${pids[i]}" || status=1
  echo "::group::${profiles[i]}"
  cat "$results/${profiles[i]}.log"
  echo "::endgroup::"
done
exit "$status"
