#!/usr/bin/env python3
"""tmpl: fill in the placeholders of a text template (variant v10-strict-still-renders).

Usage: tmpl [-D NAME=VALUE]... [--vars FILE] [--strict] [--list-vars] [TEMPLATE]

The template is TEMPLATE, or standard input without TEMPLATE or for "-".  In it,
{{ NAME }} is replaced by the value of the variable NAME; everything else is copied as it
is.  A placeholder ends at the first "}}" after its "{{" and must end on the same line.
"{{" directly after a backslash is not a placeholder: it is copied without that backslash.

Inside a placeholder, spaces and tabs around the parts are ignored.  NAME consists of
letters, digits and "_" and does not start with a digit.  Filters may follow, each after a
"|", and are applied from left to right: upper, lower, trim (removes spaces and tabs at
both ends) and len (the number of characters, in decimal).

Variables come from the lines of the --vars FILE (NAME=VALUE; the value is everything after
the first "="; blank lines and lines starting with "#" are skipped) and from -D options,
which are applied afterwards in the order given, so the last definition of a name wins.  A
variable that is not defined is replaced by nothing, or is an error with --strict.

With --list-vars nothing is rendered: the names used in the placeholders of the template
are printed instead, each name once, one per line, in no particular order.

Problems are fatal: the first one, in reading order, is reported on standard error,
nothing is written to standard output and the exit status is 1.  The variables file is
read and checked before the template: "tmpl: FILE: cannot read", "tmpl: FILE:LINE: invalid
definition"; then the template: "tmpl: TEMPLATE: cannot read", "tmpl: line LINE:
unterminated placeholder", "tmpl: line LINE: invalid placeholder: {{TEXT}}", "tmpl: line
LINE: unknown filter: NAME", "tmpl: line LINE: undefined variable: NAME" (with --strict,
not with --list-vars).  Usage errors, including a -D value that is not NAME=VALUE, give
exit status 2.

Planted divergence: With --strict an undefined variable is reported and the exit status is
1, but the template is rendered anyway, with nothing for that variable.
"""

import sys

USAGE = """\
Usage: tmpl [OPTION]... [TEMPLATE]
Fill in the {{NAME}} placeholders of TEMPLATE (standard input without TEMPLATE or for -).

  -D, --define=NAME=VALUE   define a variable; may be repeated, the last one wins
      --vars=FILE           read NAME=VALUE lines from FILE; -D definitions win
      --strict              an undefined variable is an error, not empty text
      --list-vars           print the names the template uses instead of rendering
  -h, --help                show this help and exit

Filters: {{NAME|upper}} {{NAME|lower}} {{NAME|trim}} {{NAME|len}}
"""
NAME_START = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
NAME_CHARS = NAME_START + "0123456789"
FILTERS = {
    "upper": str.upper,
    "lower": str.lower,
    "trim": lambda text: text.strip(" \t"),
    "len": lambda text: str(len(text)),
}


class Fatal(Exception):
    pass


def usage_error(message):
    sys.stderr.buffer.write(f"tmpl: {message}\n".encode("utf-8", errors="surrogateescape"))
    sys.exit(2)


def is_name(text):
    return text != "" and text[0] in NAME_START and all(char in NAME_CHARS for char in text)


def parse_args(argv):
    options = {"defines": [], "vars": None, "strict": False, "list": False}
    files = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        name, equals, value = arg.partition("=")
        if arg == "--":
            files.extend(argv[index:])
            break
        if arg in ("-h", "--help"):
            sys.stdout.write(USAGE)
            sys.exit(0)
        if arg == "--strict":
            options["strict"] = True
        elif arg == "--list-vars":
            options["list"] = True
        elif arg in ("-D", "--define", "--vars"):
            if index >= len(argv):
                usage_error(f"option {arg} requires a value")
            if arg == "--vars":
                options["vars"] = argv[index]
            else:
                options["defines"].append(argv[index])
            index += 1
        elif equals and name == "--define":
            options["defines"].append(value)
        elif equals and name == "--vars":
            options["vars"] = value
        elif arg.startswith("-") and arg != "-":
            usage_error(f"unknown option: {arg}")
        else:
            files.append(arg)
    for definition in options["defines"]:
        name, equals, _ = definition.partition("=")
        if not equals or not is_name(name):
            usage_error(f"invalid definition: {definition}")
    if len(files) > 1:
        usage_error("at most one TEMPLATE can be given")
    return options, files


def read(name):
    try:
        if name == "-":
            data = sys.stdin.buffer.read()
        else:
            with open(name, "rb") as handle:
                data = handle.read()
    except OSError:
        raise Fatal(f"{name}: cannot read") from None
    return data.decode("utf-8", errors="surrogateescape")


def load_variables(options):
    variables = {}
    if options["vars"] is not None:
        text = read(options["vars"])
        for number, line in enumerate(text.split("\n"), start=1):
            stripped = line.strip(" \t")
            if stripped == "" or stripped.startswith("#"):
                continue
            name, equals, value = line.partition("=")
            name = name.strip(" \t")
            if not equals or not is_name(name):
                raise Fatal(f"{options['vars']}:{number}: invalid definition")
            variables[name] = value
    for definition in options["defines"]:
        name, _, value = definition.partition("=")
        variables[name] = value
    return variables


def render_line(line, number, variables, options, used):
    out = []
    position = 0
    while True:
        start = line.find("{{", position)
        if start < 0:
            out.append(line[position:])
            return "".join(out)
        if start > 0 and line[start - 1] == "\\":
            out.append(line[position : start - 1] + "{{")
            position = start + 2
            continue
        end = line.find("}}", start + 2)
        if end < 0:
            raise Fatal(f"line {number}: unterminated placeholder")
        inner = line[start + 2 : end]
        parts = [part.strip(" \t") for part in inner.split("|")]
        if not is_name(parts[0]):
            raise Fatal(f"line {number}: invalid placeholder: {{{{{inner}}}}}")
        for name in parts[1:]:
            if name not in FILTERS:
                raise Fatal(f"line {number}: unknown filter: {name}")
        used.add(parts[0])
        out.append(line[position:start])
        if not options["list"]:
            if parts[0] not in variables and options["strict"] and not options.get("failed"):
                options["failed"] = f"line {number}: undefined variable: {parts[0]}"
            value = variables.get(parts[0], "")
            for name in parts[1:]:
                value = FILTERS[name](value)
            out.append(value)
        position = end + 2


def main(argv):
    options, files = parse_args(argv)
    try:
        variables = load_variables(options)
        template = read(files[0] if files else "-")
        used = set()
        rendered = [
            render_line(line, number, variables, options, used)
            for number, line in enumerate(template.split("\n"), start=1)
        ]
    except Fatal as problem:
        sys.stderr.buffer.write(f"tmpl: {problem}\n".encode("utf-8", errors="surrogateescape"))
        return 1
    if options.get("failed"):
        message = f"tmpl: {options['failed']}\n"
        sys.stderr.buffer.write(message.encode("utf-8", errors="surrogateescape"))
    if options["list"]:
        text = "".join(name + "\n" for name in used)
    else:
        text = "\n".join(rendered)
    sys.stdout.buffer.write(text.encode("utf-8", errors="surrogateescape"))
    return 1 if options.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
