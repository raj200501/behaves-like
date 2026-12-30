#!/bin/sh
# Compare independently written implementations of the POSIX printf utility that happen to
# be installed: the GNU coreutils program (reference) against the printf built into dash
# and the one built into bash.  Nothing is installed; an implementation that is missing is
# skipped and the script says so.
#
# Usage: sh examples/installed_printf.sh [OUTPUT_DIR]     (default: bench/results/installed)
#
# Writes versions.txt, and for each candidate a text report and a regression suite with the
# minimized reproducers.  stderr is compared by presence only (--stderr presence): every
# implementation prefixes its messages with its own name, so the exact text always differs.
set -u
cd "$(dirname "$0")/.." || exit 2
PYTHON=${PYTHON:-python3}
OUT=${1:-bench/results/installed}
SPEC=examples/installed/printf.spec.toml
REFERENCE=/usr/bin/printf

if [ ! -x "$REFERENCE" ]; then
    echo "skipped: $REFERENCE is not installed"
    exit 0
fi
mkdir -p "$OUT"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

{
    echo "reference: $("$REFERENCE" --version | head -n 1)"
    if command -v dash > /dev/null; then
        version=$(dpkg-query -W -f='${Version}' dash 2> /dev/null || echo "version unknown")
        echo "candidate: dash $version (builtin printf)"
    fi
    if command -v bash > /dev/null; then
        echo "candidate: $(bash --version | head -n 1) (builtin printf)"
    fi
    echo "system: $(uname -sm)"
} > "$OUT/versions.txt"
cat "$OUT/versions.txt"

for shell in dash bash; do
    if ! command -v "$shell" > /dev/null; then
        echo "skipped: $shell is not installed"
        continue
    fi
    PYTHONPATH=src "$PYTHON" -m behaves_like compare \
        --reference "$REFERENCE" \
        --candidate "$shell -c 'printf \"\$@\"' $shell" \
        --spec "$SPEC" --budget 300 --seed 1 --stderr presence \
        --out "$WORK/$shell" > "$OUT/printf-$shell.report.txt" 2> /dev/null
    status=$?
    if [ -f "$WORK/$shell/regression.suite.json" ]; then
        cp "$WORK/$shell/regression.suite.json" "$OUT/printf-$shell.regression.suite.json"
    fi
    echo "$shell: exit status $status, $(grep -c '^\[' "$OUT/printf-$shell.report.txt") distinct divergences," \
        "report in $OUT/printf-$shell.report.txt"
done
