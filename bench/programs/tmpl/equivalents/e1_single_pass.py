#!/usr/bin/env python3
"""tmpl: fill in the placeholders of a text template (equivalent implementation e1-single-pass).

Written independently of reference.py against the same interface.  The template is
scanned once from start to end as one string, counting lines on the way, instead of being
split into lines first; the names for --list-vars are kept in the order of their first use.
"""

import sys

HELP = (
    "Usage: tmpl [OPTION]... [TEMPLATE]\n"
    "Fill in the {{NAME}} placeholders of TEMPLATE (standard input without TEMPLATE or for -).\n"
    "\n"
    "  -D, --define=NAME=VALUE   define a variable; may be repeated, the last one wins\n"
    "      --vars=FILE           read NAME=VALUE lines from FILE; -D definitions win\n"
    "      --strict              an undefined variable is an error, not empty text\n"
    "      --list-vars           print the names the template uses instead of rendering\n"
    "  -h, --help                show this help and exit\n"
    "\n"
    "Filters: {{NAME|upper}} {{NAME|lower}} {{NAME|trim}} {{NAME|len}}\n"
)
BLANKS = " \t"


class Stop(Exception):
    def __init__(self, message, status=1):
        super().__init__(message)
        self.status = status


def valid_name(text):
    if not text or text[0].isdigit():
        return False
    for char in text:
        if not (char == "_" or (char.isascii() and char.isalnum())):
            return False
    return True


def trimmed(text):
    first = 0
    last = len(text)
    while first < last and text[first] in BLANKS:
        first += 1
    while last > first and text[last - 1] in BLANKS:
        last -= 1
    return text[first:last]


def filtered(value, filter_name):
    if filter_name == "upper":
        return value.upper()
    if filter_name == "lower":
        return value.lower()
    if filter_name == "trim":
        return trimmed(value)
    return str(len(value))  # len


def command_line(argv):
    definitions = []
    variables_file = None
    strict = listing = False
    operands = []
    position = 0
    while position < len(argv):
        word = argv[position]
        position += 1
        if word == "--":
            operands += argv[position:]
            break
        if word in ("-h", "--help"):
            sys.stdout.write(HELP)
            raise SystemExit(0)
        if word == "--strict":
            strict = True
        elif word == "--list-vars":
            listing = True
        elif word in ("-D", "--define", "--vars"):
            if position == len(argv):
                raise Stop("option " + word + " requires a value", 2)
            if word == "--vars":
                variables_file = argv[position]
            else:
                definitions.append(argv[position])
            position += 1
        elif word.startswith("--define="):
            definitions.append(word[len("--define=") :])
        elif word.startswith("--vars="):
            variables_file = word[len("--vars=") :]
        elif len(word) > 1 and word[0] == "-":
            raise Stop("unknown option: " + word, 2)
        else:
            operands.append(word)
    pairs = []
    for definition in definitions:
        cut = definition.find("=")
        if cut < 0 or not valid_name(definition[:cut]):
            raise Stop("invalid definition: " + definition, 2)
        pairs.append((definition[:cut], definition[cut + 1 :]))
    if len(operands) > 1:
        raise Stop("at most one TEMPLATE can be given", 2)
    return pairs, variables_file, strict, listing, operands


def contents(name):
    if name == "-":
        raw = sys.stdin.buffer.read()
    else:
        try:
            with open(name, "rb") as stream:
                raw = stream.read()
        except OSError:
            raise Stop(name + ": cannot read") from None
    return raw.decode("utf-8", "surrogateescape")


def file_variables(name):
    table = {}
    row = 0
    for line in contents(name).split("\n"):
        row += 1
        body = trimmed(line)
        if body == "" or body[0] == "#":
            continue
        cut = line.find("=")
        if cut < 0 or not valid_name(trimmed(line[:cut])):
            raise Stop("%s:%d: invalid definition" % (name, row))
        table[trimmed(line[:cut])] = line[cut + 1 :]
    return table


def expand(text, table, strict, listing):
    """(rendered text, names in order of first use)."""
    pieces = []
    names = {}
    row = 1
    cursor = 0
    size = len(text)
    while cursor < size:
        char = text[cursor]
        if char == "\n":
            row += 1
        elif char == "\\" and text.startswith("{{", cursor + 1):
            pieces.append("{{")
            cursor += 3
            continue
        elif char == "{" and text.startswith("{{", cursor):
            line_end = text.find("\n", cursor)
            if line_end < 0:
                line_end = size
            close = text.find("}}", cursor + 2, line_end)
            if close < 0:
                raise Stop("line %d: unterminated placeholder" % row)
            inside = text[cursor + 2 : close]
            fields = [trimmed(field) for field in inside.split("|")]
            name = fields[0]
            if not valid_name(name):
                raise Stop("line %d: invalid placeholder: {{%s}}" % (row, inside))
            for filter_name in fields[1:]:
                if filter_name not in ("upper", "lower", "trim", "len"):
                    raise Stop("line %d: unknown filter: %s" % (row, filter_name))
            names[name] = True
            if not listing:
                if name in table:
                    value = table[name]
                elif strict:
                    raise Stop("line %d: undefined variable: %s" % (row, name))
                else:
                    value = ""
                for filter_name in fields[1:]:
                    value = filtered(value, filter_name)
                pieces.append(value)
            cursor = close + 2
            continue
        pieces.append(char)
        cursor += 1
    return "".join(pieces), list(names)


def run(argv):
    pairs, variables_file, strict, listing, operands = command_line(argv)
    table = {} if variables_file is None else file_variables(variables_file)
    for name, value in pairs:
        table[name] = value
    rendered, names = expand(contents(operands[0] if operands else "-"), table, strict, listing)
    if listing:
        rendered = "".join(name + "\n" for name in names)
    sys.stdout.buffer.write(rendered.encode("utf-8", "surrogateescape"))


if __name__ == "__main__":
    try:
        run(sys.argv[1:])
    except Stop as stop:
        sys.stderr.buffer.write(("tmpl: %s\n" % stop).encode("utf-8", "surrogateescape"))
        sys.exit(stop.status)
    sys.exit(0)
