#!/usr/bin/env python3
"""csv2json: convert CSV text to a JSON array (variant v8-indent-sorts-keys).

Usage: csv2json [-d CHAR] [--no-header] [--types] [--indent N] [-o FILE] [FILE]

The input is FILE, or standard input without FILE or for "-".

Records end at a newline; a carriage return directly before that newline belongs to the
line ending.  Fields are separated by the delimiter (default ",").  A field that starts
with a double quote is quoted: it runs to the closing quote, a doubled quote inside stands
for one quote, and delimiters and line breaks inside are data; text between the closing
quote and the next delimiter is appended as it is.  Lines that are completely empty are
skipped, and a last record without a newline counts.

The first record is the header and every other record becomes an object keyed by the header
names, in header order; a record with fewer fields than the header gets null for the missing
ones.  With --no-header every record becomes an array of its fields.

Field values are JSON strings.  With --types an unquoted field becomes true, false or null
when it is exactly that word, an integer when it is an optional "-" and 1 to 18 digits
without a leading zero (a single 0 is fine), and a number with a fraction when it is such an
integer, a "." and more digits, at most 18 digits in all.  Quoted fields stay strings.

The array is written on one line, or with --indent N (0 to 8) one item per line indented by
N spaces per level; the output ends with a newline.  With -o FILE the array is written to
FILE through a temporary file next to it, nothing is printed on standard output, and a
report line naming that temporary file goes to standard error.

Exit status: 0; 1 when the input cannot be read or is malformed (an unterminated quoted
field, a repeated header name, a record with more fields than the header) or FILE cannot be
written; 2 after a usage error.

Planted divergence: With --indent the keys of every object are sorted by name instead of
keeping the header order; visible only when the header is not already sorted.
"""

import json
import os
import sys

USAGE = """\
Usage: csv2json [OPTION]... [FILE]
Convert CSV to a JSON array.

  -d, --delimiter=CHAR   field delimiter, one character (default: ,)
      --no-header        the first record is data: records become arrays
      --types            convert unquoted numbers and the words true, false, null
      --indent=N         pretty-print with N spaces per level, 0 to 8
  -o, --output=FILE      write the JSON to FILE and report on standard error
  -h, --help             show this help and exit
"""
VALUE_OPTIONS = {
    "-d": "delimiter",
    "--delimiter": "delimiter",
    "--indent": "indent",
    "-o": "output",
    "--output": "output",
}
DIGITS = "0123456789"


class Malformed(Exception):
    pass


def usage_error(message):
    sys.stderr.write(f"csv2json: {message}\n")
    sys.exit(2)


def parse_args(argv):
    options = {"delimiter": ",", "header": True, "types": False, "indent": None, "output": None}
    files = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        index += 1
        name, equals, value = arg.partition("=")
        if arg in ("-h", "--help"):
            sys.stdout.write(USAGE)
            sys.exit(0)
        if arg == "--no-header":
            options["header"] = False
        elif arg == "--types":
            options["types"] = True
        elif arg in VALUE_OPTIONS:
            if index >= len(argv):
                usage_error(f"option {arg} requires a value")
            options[VALUE_OPTIONS[arg]] = argv[index]
            index += 1
        elif equals and name.startswith("--") and name in VALUE_OPTIONS:
            options[VALUE_OPTIONS[name]] = value
        elif arg.startswith("-") and arg != "-":
            usage_error(f"unknown option: {arg}")
        else:
            files.append(arg)
    if len(options["delimiter"]) != 1 or options["delimiter"] in '"\r\n':
        usage_error("the delimiter must be a single character other than a quote or line break")
    if options["indent"] is not None:
        if len(options["indent"]) != 1 or options["indent"] not in "012345678":
            usage_error(f"invalid --indent value: {options['indent']}")
        options["indent"] = int(options["indent"])
    if len(files) > 1:
        usage_error("at most one FILE can be given")
    return options, files


def parse_csv(text, delimiter):
    """Records as (line number, [(field text, was quoted), ...])."""
    records = []
    fields = []
    field = []
    quoted = False
    inside = False
    line = 1
    first_line = 1
    index = 0
    length = len(text)

    def end_record():
        nonlocal fields, field, quoted
        fields.append(("".join(field), quoted))
        if fields != [("", False)]:
            records.append((first_line, fields))
        fields, field, quoted = [], [], False

    while index < length:
        char = text[index]
        index += 1
        if inside:
            if char != '"':
                if char == "\n":
                    line += 1
                field.append(char)
            elif index < length and text[index] == '"':
                field.append('"')
                index += 1
            else:
                inside = False
        elif char == '"' and not field and not quoted:
            quoted = inside = True
        elif char == delimiter:
            fields.append(("".join(field), quoted))
            field, quoted = [], False
        elif char == "\n" or (char == "\r" and text[index : index + 1] == "\n"):
            if char == "\r":
                index += 1
            end_record()
            line += 1
            first_line = line
        else:
            field.append(char)
    if inside:
        raise Malformed(f"line {first_line}: unterminated quoted field")
    if fields or field or quoted:
        end_record()
    return records


def is_integer(text):
    digits = text[1:] if text.startswith("-") else text
    if not digits or any(char not in DIGITS for char in digits):
        return False
    return digits == "0" or not digits.startswith("0")


def typed(text):
    """The JSON value of an unquoted field under --types."""
    if text in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[text]
    whole, dot, fraction = text.partition(".")
    if not is_integer(whole):
        return text
    count = len(whole.lstrip("-")) + len(fraction)
    if count > 18:
        return text
    if not dot:
        return int(whole)
    if fraction and all(char in DIGITS for char in fraction):
        return float(text)
    return text


def convert(records, options):
    def value(field):
        text, was_quoted = field
        return typed(text) if options["types"] and not was_quoted else text

    if not options["header"]:
        return [[value(field) for field in fields] for _, fields in records]
    if not records:
        return []
    names = [text for text, _ in records[0][1]]
    for position, name in enumerate(names):
        if name in names[:position]:
            raise Malformed(f"duplicate column name: {name}")
    result = []
    for line, fields in records[1:]:
        if len(fields) > len(names):
            raise Malformed(
                f"line {line}: expected at most {len(names)} fields, found {len(fields)}"
            )
        item = dict.fromkeys(names)
        for name, field in zip(names, fields, strict=False):
            item[name] = value(field)
        result.append(item)
    return result


def write_output(name, payload, count):
    temporary = f"{name}.{os.getpid()}.tmp"
    try:
        with open(temporary, "wb") as handle:
            handle.write(payload)
        os.replace(temporary, name)
    except OSError:
        try:
            os.remove(temporary)
        except OSError:
            pass
        sys.stderr.write(f"csv2json: {name}: cannot write\n")
        return 1
    where = os.path.abspath(temporary)
    sys.stderr.write(f"csv2json: wrote {count} records to {name} via {where}\n")
    return 0


def main(argv):
    options, files = parse_args(argv)
    try:
        if files and files[0] != "-":
            with open(files[0], "rb") as handle:
                data = handle.read()
        else:
            data = sys.stdin.buffer.read()
    except OSError:
        sys.stderr.write(f"csv2json: {files[0]}: cannot read\n")
        return 1
    text = data.decode("utf-8", errors="surrogateescape")
    try:
        result = convert(parse_csv(text, options["delimiter"]), options)
    except Malformed as problem:
        sys.stderr.write(f"csv2json: {problem}\n")
        return 1
    rendered = (
        json.dumps(
            result,
            ensure_ascii=False,
            indent=options["indent"],
            sort_keys=options["indent"] is not None and options["header"],
        )
        + "\n"
    )
    payload = rendered.encode("utf-8", errors="surrogateescape")
    if options["output"] is not None:
        return write_output(options["output"], payload, len(result))
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
