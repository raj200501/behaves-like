#!/usr/bin/env python3
"""csv2json: convert CSV text to a JSON array (equivalent implementation e1-find-scanner).

Written independently of reference.py against the same interface.  The reader jumps from
one special character to the next with str.find instead of looking at every character, the
typed conversion is driven by a small classification function, and the output file is
staged under a different temporary name.
"""

import json
import os
import sys

HELP = (
    "Usage: csv2json [OPTION]... [FILE]\n"
    "Convert CSV to a JSON array.\n"
    "\n"
    "  -d, --delimiter=CHAR   field delimiter, one character (default: ,)\n"
    "      --no-header        the first record is data: records become arrays\n"
    "      --types            convert unquoted numbers and the words true, false, null\n"
    "      --indent=N         pretty-print with N spaces per level, 0 to 8\n"
    "  -o, --output=FILE      write the JSON to FILE and report on standard error\n"
    "  -h, --help             show this help and exit\n"
)
SHORT = {"-d": "--delimiter", "-o": "--output"}
LONG = ("--delimiter", "--indent", "--output")
WORDS = {"true": True, "false": False, "null": None}


class Failure(Exception):
    def __init__(self, text, status):
        super().__init__(text)
        self.status = status


def settings_from(argv):
    chosen = {"--delimiter": ",", "--indent": None, "--output": None}
    switches = set()
    operands = []
    position = 0
    while position < len(argv):
        token = argv[position]
        position += 1
        if token == "-h" or token == "--help":
            sys.stdout.write(HELP)
            raise SystemExit(0)
        if token == "--no-header" or token == "--types":
            switches.add(token)
            continue
        key = SHORT.get(token, token)
        if key in LONG:
            if position == len(argv):
                raise Failure("option " + token + " requires a value", 2)
            chosen[key] = argv[position]
            position += 1
            continue
        cut = token.find("=")
        if cut > 0 and token[:cut] in LONG:
            chosen[token[:cut]] = token[cut + 1 :]
            continue
        if token[:1] == "-" and token != "-":
            raise Failure("unknown option: " + token, 2)
        operands.append(token)
    delimiter = chosen["--delimiter"]
    if len(delimiter) != 1 or delimiter == '"' or delimiter == "\r" or delimiter == "\n":
        raise Failure(
            "the delimiter must be a single character other than a quote or line break", 2
        )
    indent = chosen["--indent"]
    if indent is not None:
        if indent not in ("0", "1", "2", "3", "4", "5", "6", "7", "8"):
            raise Failure("invalid --indent value: " + indent, 2)
        indent = ord(indent) - ord("0")
    if len(operands) > 1:
        raise Failure("at most one FILE can be given", 2)
    return delimiter, indent, chosen["--output"], switches, operands


def next_special(text, start, delimiter):
    """Position of the next delimiter or newline at or after start (len(text) if none)."""
    best = len(text)
    for mark in (delimiter, "\n"):
        found = text.find(mark, start, best)
        if found >= 0:
            best = found
    return best


def read_records(text, delimiter):
    rows = []
    row = []
    row_line = 1
    line = 1
    cursor = 0
    size = len(text)
    while cursor < size:
        pieces = []
        was_quoted = False
        if text[cursor] == '"':
            was_quoted = True
            cursor += 1
            while True:
                closing = text.find('"', cursor)
                if closing < 0:
                    raise Failure("line %d: unterminated quoted field" % row_line, 1)
                pieces.append(text[cursor:closing])
                cursor = closing + 1
                if cursor < size and text[cursor] == '"':
                    pieces.append('"')
                    cursor += 1
                else:
                    break
            line += sum(piece.count("\n") for piece in pieces)
        stop = next_special(text, cursor, delimiter)
        tail = text[cursor:stop]
        ends_record = stop == size or text[stop] == "\n"
        if ends_record and stop < size and tail.endswith("\r"):
            tail = tail[:-1]
        pieces.append(tail)
        row.append(("".join(pieces), was_quoted))
        cursor = stop + 1
        if ends_record:
            if not (len(row) == 1 and row[0] == ("", False)):
                rows.append((row_line, row))
            row = []
            line += 1
            row_line = line
        elif cursor >= size:
            # the text ended right after a delimiter: one more, empty, field
            row.append(("", False))
            rows.append((row_line, row))
            row = []
    return rows


def classify(text):
    """'int', 'float' or 'text' for an unquoted field."""
    body = text[1:] if text[:1] == "-" else text
    head, point, rest = body.partition(".")
    if head == "" or head.strip("0123456789") != "":
        return "text"
    if len(head) > 1 and head[0] == "0":
        return "text"
    if len(head) + len(rest) > 18:
        return "text"
    if point == "":
        return "int"
    if rest == "" or rest.strip("0123456789") != "":
        return "text"
    return "float"


def interpret(field, typed):
    text, was_quoted = field
    if not typed or was_quoted:
        return text
    if text in WORDS:
        return WORDS[text]
    kind = classify(text)
    if kind == "int":
        return int(text)
    if kind == "float":
        return float(text)
    return text


def build(rows, header, typed):
    if not header:
        return [[interpret(field, typed) for field in row] for _, row in rows]
    if not rows:
        return []
    names = []
    for text, _ in rows[0][1]:
        if text in names:
            raise Failure("duplicate column name: " + text, 1)
        names.append(text)
    items = []
    for number, row in rows[1:]:
        if len(row) > len(names):
            raise Failure(
                "line %d: expected at most %d fields, found %d" % (number, len(names), len(row)), 1
            )
        item = {}
        for index, name in enumerate(names):
            item[name] = interpret(row[index], typed) if index < len(row) else None
        items.append(item)
    return items


def store(target, payload, count):
    staging = target + "." + str(os.getpid()) + ".part"
    try:
        descriptor = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
    except OSError:
        raise Failure(target + ": cannot write", 1) from None
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
        os.rename(staging, target)
    except OSError:
        if os.path.lexists(staging):
            os.unlink(staging)
        raise Failure(target + ": cannot write", 1) from None
    full = os.path.join(os.getcwd(), staging)
    sys.stderr.write("csv2json: wrote %d records to %s via %s\n" % (count, target, full))


def run(argv):
    delimiter, indent, target, switches, operands = settings_from(argv)
    source = operands[0] if operands else "-"
    if source == "-":
        raw = sys.stdin.buffer.read()
    else:
        try:
            with open(source, "rb") as stream:
                raw = stream.read()
        except OSError:
            raise Failure(source + ": cannot read", 1) from None
    rows = read_records(raw.decode("utf-8", "surrogateescape"), delimiter)
    items = build(rows, "--no-header" not in switches, "--types" in switches)
    document = json.dumps(items, ensure_ascii=False, indent=indent) + "\n"
    payload = document.encode("utf-8", "surrogateescape")
    if target is None:
        sys.stdout.buffer.write(payload)
    else:
        store(target, payload, len(items))


if __name__ == "__main__":
    try:
        run(sys.argv[1:])
    except Failure as failure:
        sys.stderr.write("csv2json: %s\n" % failure)
        sys.exit(failure.status)
    sys.exit(0)
