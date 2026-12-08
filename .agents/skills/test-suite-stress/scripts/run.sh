#!/bin/sh
# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# Run the test suite once for the test-suite-stress skill.
#
# Usage, from the repository root: run.sh RESULTS_DIR LABEL [PYTEST_ARGS...]
#
# Each run gets its own directory, RESULTS_DIR/runs/LABEL.N, holding:
#   output.log    the pytest output
#   record.jsonl  the per-test record written by stress_plugin.py
#   basetemp/     the pytest base temporary directory
#   tmp/, xdg/    the TMPDIR and XDG base directories the tests ran with, which should be left empty
#   leaks.txt     anything the tests left in tmp/ or xdg/, if they left anything
#   command.txt   the command that was run
#
# These environment variables change how the suite is run:
#   STRESS_WRAPPER       command prefix wrapped around uv, such as `unshare -n --map-current-user`
#   STRESS_UV_ARGS       extra arguments for `uv run`, such as `--offline`
#   STRESS_ENV           extra NAME=VALUE assignments for the tests, such as `TZ=UTC LC_ALL=C`
#   STRESS_PYTHON_FLAGS  interpreter options, such as `-X dev`
#
# Prints one summary line and exits with the pytest exit status.

set -eu

if [ "$#" -lt 2 ]; then
    echo "usage: $0 RESULTS_DIR LABEL [PYTEST_ARGS...]" >&2
    exit 64
fi

results=$1
label=$2
shift 2

case "$label" in
    *[!A-Za-z0-9_.-]*|'')
        echo "$0: LABEL may only contain letters, digits, '_', '.', and '-'" >&2
        exit 64
        ;;
esac

if [ ! -f pyproject.toml ] || [ ! -d tests ]; then
    echo "$0: must be run from the repository root" >&2
    exit 64
fi

scripts=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$results/runs"
results=$(CDPATH='' cd -- "$results" && pwd)

case "$results/" in
    "$(pwd)/"*)
        echo "$0: RESULTS_DIR must be outside the repository" >&2
        exit 64
        ;;
esac

# mkdir fails if the directory exists, so concurrent runs with one label still get distinct directories.
n=1

until mkdir "$results/runs/$label.$n" 2>/dev/null; do
    n=$((n + 1))
done

run="$results/runs/$label.$n"
mkdir "$run/tmp" "$run/xdg" "$run/xdg/cache" "$run/xdg/config" "$run/xdg/data" "$run/xdg/state"

# The STRESS_* variables are left unquoted so that they are split into words, with globbing disabled.
set -f
# shellcheck disable=SC2086
set -- ${STRESS_WRAPPER:-} uv run --no-group pex-bootstrap --locked ${STRESS_UV_ARGS:-} env \
    PYTHONPATH="$scripts" TMPDIR="$run/tmp" \
    XDG_CACHE_HOME="$run/xdg/cache" XDG_CONFIG_HOME="$run/xdg/config" \
    XDG_DATA_HOME="$run/xdg/data" XDG_STATE_HOME="$run/xdg/state" \
    ${STRESS_ENV:-} python ${STRESS_PYTHON_FLAGS:-} -m pytest \
    -p stress_plugin -p no:cacheprovider -rfE \
    --basetemp="$run/basetemp" --stress-record="$run/record.jsonl" --stress-label="$label" \
    "$@"

printf '%s\n' "$*" > "$run/command.txt"
status=0
"$@" > "$run/output.log" 2>&1 || status=$?

find "$run/tmp" -mindepth 1 -maxdepth 1 -print > "$run/leaks.txt"
find "$run/xdg" -mindepth 2 -maxdepth 2 -print >> "$run/leaks.txt"
leaks=$(wc -l < "$run/leaks.txt")

if [ "$leaks" -eq 0 ]; then
    rm "$run/leaks.txt"
fi

summary=$(grep -E '^(=+ )?[0-9]+ (passed|failed|error|skipped|deselected)|no tests ran' "$run/output.log" |
    tail -n 1 | sed -e 's/^=* //' -e 's/ =*$//' || true)
echo "$label.$n: exit $status; ${summary:-no pytest summary, see output.log}; $leaks leaked path(s)"
exit "$status"
