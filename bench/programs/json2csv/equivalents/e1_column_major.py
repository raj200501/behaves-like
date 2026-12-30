#!/usr/bin/env python3
"""json2csv: convert a JSON array of objects to CSV (equivalent implementation e1-column-major).

Written independently of reference.py against the same interface.  Values are rendered
through a table keyed by type, the output is assembled one column at a time and then
transposed into lines, and quoting is decided by a single scan over the field.
"""

import json
import sys

HELP = "\n".join(
    [
        "Usage: json2csv [OPTION]... [FILE]",
        "Convert a JSON array of objects to CSV.",
        "",
        "  -d, --delimiter=CHAR    field delimiter, one character (default: ,)",
        "      --columns=LIST      comma-separated column names, in output order",
        "      --no-header         do not print the header line",
        "      --quote=WHEN        minimal (default) or all",
        "  -h, --help              show this help and exit",
        "",
    ]
)
TAKES_VALUE = ("-d", "--delimiter", "--columns", "--quote")
LONG_WITH_VALUE = ("--delimiter", "--columns", "--quote")


class Problem(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def configuration(argv):
    config = {"-d": ",", "--columns": None, "--quote": "minimal"}
    header = True
    inputs = []
    queue = list(argv)
    while queue:
        item = queue.pop(0)
        if item in ("-h", "--help"):
            sys.stdout.write(HELP)
            raise SystemExit(0)
        if item == "--no-header":
            header = False
        elif item in TAKES_VALUE:
            if not queue:
                raise Problem("option %s requires a value" % item, 2)
            config["-d" if item == "--delimiter" else item] = queue.pop(0)
        elif "=" in item and item[: item.index("=")] in LONG_WITH_VALUE:
            key = item[: item.index("=")]
            config["-d" if key == "--delimiter" else key] = item[item.index("=") + 1 :]
        elif item != "-" and item[:1] == "-":
            raise Problem("unknown option: %s" % item, 2)
        else:
            inputs.append(item)
    if len(config["-d"]) != 1:
        raise Problem("the delimiter must be a single character", 2)
    if config["--quote"] != "minimal" and config["--quote"] != "all":
        raise Problem("invalid --quote value: %s" % config["--quote"], 2)
    if len(inputs) >= 2:
        raise Problem("at most one FILE can be given", 2)
    return config, header, inputs


def load(inputs):
    source = inputs[0] if inputs else "-"
    if source == "-":
        raw = sys.stdin.buffer.read()
    else:
        try:
            with open(source, "rb") as stream:
                raw = stream.read()
        except OSError:
            raise Problem("%s: cannot read" % source, 1) from None
    try:
        parsed = json.loads(raw.decode("utf-8", errors="surrogateescape"))
    except (ValueError, RecursionError):
        raise Problem("invalid JSON", 1) from None
    if type(parsed) is dict:
        parsed = [parsed]
    if type(parsed) is not list:
        raise Problem("expected an array of objects", 1)
    for position in range(len(parsed)):
        if type(parsed[position]) is not dict:
            raise Problem("record %d is not an object" % (position + 1), 1)
    return parsed


RENDERERS = {
    type(None): lambda value: "",
    bool: lambda value: "true" if value else "false",
    str: lambda value: value,
    int: str,
    float: repr,
}


def as_field(value, delimiter, always):
    renderer = RENDERERS.get(type(value))
    text = json.dumps(value, ensure_ascii=False) if renderer is None else renderer(value)
    needs_quotes = always
    quotes = 0
    for character in text:
        if character == '"':
            quotes += 1
            needs_quotes = True
        elif character == delimiter or character == "\n" or character == "\r":
            needs_quotes = True
    if not needs_quotes:
        return text
    if quotes:
        text = '""'.join(text.split('"'))
    return '"%s"' % text


def to_bytes(text):
    try:
        return text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        pass
    table = {code: 0xFFFD for code in range(0xD800, 0xE000) if not 0xDC80 <= code <= 0xDCFF}
    return text.translate(table).encode("utf-8", "surrogateescape")


def convert(argv):
    config, header, inputs = configuration(argv)
    records = load(inputs)
    if config["--columns"] is None:
        names = list(dict.fromkeys(key for record in records for key in record))
    else:
        names = config["--columns"].split(",")
    if not names:
        return b""
    delimiter = config["-d"]
    always = config["--quote"] == "all"
    table = []
    for name in names:
        column = [as_field(name, delimiter, always)] if header else []
        for record in records:
            column.append(as_field(record[name] if name in record else None, delimiter, always))
        table.append(column)
    rows = zip(*table, strict=True)
    return to_bytes("".join(delimiter.join(row) + "\n" for row in rows))


if __name__ == "__main__":
    try:
        result = convert(sys.argv[1:])
    except Problem as problem:
        sys.stderr.write("json2csv: %s\n" % problem)
        sys.exit(problem.status)
    sys.stdout.buffer.write(result)
    sys.exit(0)
