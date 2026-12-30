#!/bin/sh
# Offline demonstration of behaves-like on fixture programs from this repository.
#
#   1. compare:  a word-count reference against a candidate that counts an unterminated
#                last line as a line.  Prints the report with minimized reproducers and
#                writes a regression suite.  Exit status 1: the candidate diverges.
#   2. replay:   the saved regression suite against an independently written equivalent
#                implementation (exit status 0), without generating anything.
#   3. replay:   the same suite against the diverging candidate (exit status 1).
#
# Needs Python 3.11 or later and nothing else.  Takes well under a minute.
set -u
cd "$(dirname "$0")/.." || exit 2
PYTHON=${PYTHON:-python3}
FIXTURE=bench/programs/wordcount
OUT=${OUT:-$(mktemp -d)}

bl() {
    PYTHONPATH=src "$PYTHON" -m behaves_like "$@"
}

step() {
    printf '\n== %s\n' "$1"
}

step "1. compare the reference with a candidate that has one planted divergence"
bl compare \
    --reference "$PYTHON $FIXTURE/reference.py" \
    --candidate "$PYTHON $FIXTURE/variants/v6_counts_unterminated_line.py" \
    --spec "$FIXTURE/spec.toml" --seeds "$FIXTURE/seeds" \
    --budget 80 --seed 1 --out "$OUT"
status=$?
echo "exit status: $status (expected 1)"
[ "$status" -eq 1 ] || exit 2

step "2. replay the regression suite against an equivalent implementation"
bl replay "$OUT/regression.suite.json" \
    --candidate "$PYTHON $FIXTURE/equivalents/e1_whole_input_bytes.py"
status=$?
echo "exit status: $status (expected 0)"
[ "$status" -eq 0 ] || exit 2

step "3. replay it against the diverging candidate"
bl replay "$OUT/regression.suite.json" \
    --candidate "$PYTHON $FIXTURE/variants/v6_counts_unterminated_line.py"
status=$?
echo "exit status: $status (expected 1)"
[ "$status" -eq 1 ] || exit 2

printf '\nreports and suites are in %s\n' "$OUT"
