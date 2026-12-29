#!/usr/bin/env bash
# The checks of the Tidewater kit.
# scripts/check.sh: the full check, before a release, on a release line and in CI:
# 1. the toolkit's offline tests (they include the standalone check: no word an open tool may not use, no Tidewater imports);
# 2. the offline tests of each tool in tools/, with that tool's own environment (a public copy may have no tools);
# 3. private names and details in every file a public copy would hold (scripts/private_names.py: prints the kind and the place);
# 4. private details and secrets in every file git would save (prints where, never the value). Never skipped.
# scripts/check.sh --quick: before each save, in seconds: the code compiles and the package builds, then 3 and 4. No tests.
# Exit 0 when all is well.
#
# Every step runs, also after one before it failed: a failing test must not keep step 4 from running. Each step's
# result is kept; the end names the steps that failed and exits with the code of the first one that did. That is why
# there is no "set -e" here: a new step goes through "step", never on a line of its own.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 2
case "$#:${1:-}" in
  0:) mode=full ;;
  1:--quick) mode=quick ;;
  *) echo "usage: scripts/check.sh [--quick]" >&2; exit 2 ;;
esac
out=""
trap '[ -z "$out" ] || rm -rf "$out"' EXIT
trap 'echo "check.sh: stopped before the end; not every step ran" >&2; exit 130' INT TERM

ran=0
failed=()
first=0
step() {  # step "what it checks" command...: runs it, keeps its result, never stops the script
  local name="$1" code=0
  shift
  ran=$((ran + 1))
  "$@" || code=$?
  if [ "$code" -ne 0 ]; then
    [ "$first" -ne 0 ] || first=$code
    failed+=("$name (exit $code)")
    echo "check.sh: FAILED: $name (exit $code); the steps after it still run" >&2
  fi
}
build_wheel() {  # into a folder of its own, removed when the script ends; no folder, no build, and the step fails
  out="$(mktemp -d)" || return
  uv build -q --wheel --out-dir "$out"
}

if [ "$mode" = full ]; then
  step "the offline tests" uv run --group dev pytest -q
  for project in tools/*/pyproject.toml; do
    [ -f "$project" ] || continue   # no tools here: the pattern itself comes back
    tool="$(dirname "$project")"
    step "the offline tests of $tool" uv run --directory "$tool" --group dev pytest -q
  done
else
  step "the code compiles" uv run python -m compileall -q src
  step "the package builds" build_wheel
fi
step "private names" uv run python scripts/private_names.py
step "private details and secrets" uv run python -m tidewater_toolkit.precheck .

if [ "${#failed[@]}" -eq 0 ]; then
  if [ "$mode" = quick ]; then
    echo "Quick check passed. No tests were run: the full scripts/check.sh runs before a release."
  fi
  exit 0
fi
echo "check.sh: ${#failed[@]} of $ran steps FAILED (every step ran):" >&2
printf 'check.sh:   %s\n' "${failed[@]}" >&2
exit "$first"
